package com.clickpilot.mobile

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.app.Service
import android.bluetooth.BluetoothManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Looper
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit.SECONDS
import java.util.concurrent.atomic.AtomicInteger
import org.json.JSONObject
import org.robolectric.shadows.ShadowPowerManager
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
class SessionPlatformTest {
    @Test
    @Config(sdk = [32], qualifiers = "en")
    fun languageSelectionSurvivesNewContextAndReturnsToSystem() {
        val app: Context = RuntimeEnvironment.getApplication()
        val activity = Robolectric.buildActivity(Activity::class.java).setup().get()
        AppLanguage.select(activity, "zh-Hans")
        assertEquals("zh-Hans", AppLanguage.selection(app))
        assertEquals("按键震动", AppLanguage.localizedContext(app).getString(R.string.key_haptics))
        AppLanguage.select(activity, "en")
        assertEquals("Key vibration", AppLanguage.localizedContext(app).getString(R.string.key_haptics))
        AppLanguage.select(activity, "")
        assertEquals("", AppLanguage.selection(app))
        assertEquals("Key vibration", AppLanguage.localizedContext(app).getString(R.string.key_haptics))
    }

    @Test
    @Config(sdk = [34, 35])
    fun bluetoothServiceIsPrivateAndRequestsPlatformPrerequisites() {
        val app: Context = RuntimeEnvironment.getApplication()
        val info = app.packageManager.getServiceInfo(
            ComponentName(app, RemoteSessionService::class.java), 0)
        assertFalse(info.exported)
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE, info.foregroundServiceType)
        val declared = app.packageManager.getPackageInfo(app.packageName,
            PackageManager.PackageInfoFlags.of(PackageManager.GET_PERMISSIONS.toLong())).requestedPermissions.orEmpty().toSet()
        assertTrue(declared.containsAll(setOf(Manifest.permission.FOREGROUND_SERVICE,
            Manifest.permission.FOREGROUND_SERVICE_CONNECTED_DEVICE, Manifest.permission.BLUETOOTH_CONNECT,
            Manifest.permission.POST_NOTIFICATIONS)))
    }

    @Test
    @Config(sdk = [34, 35])
    fun v2ServiceOwnsPendingSocketAfterPageDetachesAndRejectsStaleStop() {
        val app: android.app.Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val notifications = requireNotNull(app.getSystemService(NotificationManager::class.java))
        val computer = SavedTarget("QA laptop", "AA:BB:CC:DD:EE:01")
        val listener = object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: JSONObject) = Unit
        }
        fun start(socket: PendingControlSocket) {
            assertTrue(service.requestControl(computer) {
                service.client.connectControlTransport(computer.address, service.coordinator) { socket }
            })
            assertTrue(socket.started.await(3, SECONDS))
        }
        fun stopAction(): Intent {
            val posted = notifications.activeNotifications.single().notification
            return shadowOf(posted.actions.single().actionIntent).savedIntent
        }
        try {
            service.attach(listener)
            val first = PendingControlSocket()
            start(first)
            val oldStop = stopAction()
            val oldWake = requireNotNull(ShadowPowerManager.getLatestWakeLock())
            assertTrue(service.hasControlForeground())
            assertTrue(oldWake.isHeld)
            service.detach(listener)
            assertTrue(service.hasControlForeground())
            assertNull(service.coordinator.snapshot().active)
            assertTrue(oldWake.isHeld)
            assertEquals(0, first.closes.get())

            assertEquals(Service.START_NOT_STICKY, service.onStartCommand(oldStop, 0, 1))
            assertFalse(service.hasControlForeground())
            assertFalse(oldWake.isHeld)
            assertTrue(notifications.activeNotifications.isEmpty())
            assertEquals(1, first.closes.get())

            val second = PendingControlSocket()
            start(second)
            val newStop = stopAction()
            assertNotEquals(oldStop.data, newStop.data)
            service.onStartCommand(oldStop, 0, 2)
            assertTrue(service.hasControlForeground())
            assertEquals(0, second.closes.get())
            service.onStartCommand(newStop, 0, 3)
            assertFalse(service.hasControlForeground())
            assertEquals(1, second.closes.get())
        } finally {
            controller.destroy()
        }
    }

    @Test
    @Config(sdk = [34])
    fun v2ForegroundRollsBackAfterSocketCreationFailsOrAnUnusedAttemptExpires() {
        val app: android.app.Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val notifications = requireNotNull(app.getSystemService(NotificationManager::class.java))
        val computer = SavedTarget("QA laptop", "AA:BB:CC:DD:EE:01")
        try {
            assertFalse(service.requestControl(computer) {
                service.client.connectControlTransport(computer.address, service.coordinator) { throw IOException("test") }
            })
            assertFalse(service.hasControlForeground())
            assertFalse(requireNotNull(ShadowPowerManager.getLatestWakeLock()).isHeld)
            assertTrue(notifications.activeNotifications.isEmpty())

            val pending = PendingControlSocket()
            assertTrue(service.requestControl(computer) {
                service.client.connectControlTransport(computer.address, service.coordinator, timeoutMs = 800) { pending }
            })
            assertTrue(pending.started.await(3, SECONDS))
            assertTrue(service.client.cancelOpeningControlSwitch())
            assertTrue(pending.closed.await(3, SECONDS))
            val deadline = System.nanoTime() + 2_000_000_000L
            do {
                shadowOf(Looper.getMainLooper()).idle()
                if (!service.hasControlForeground()) break
                Thread.sleep(10)
            } while (System.nanoTime() < deadline)
            assertFalse(service.hasControlForeground())
            assertFalse(requireNotNull(ShadowPowerManager.getLatestWakeLock()).isHeld)
            assertTrue(notifications.activeNotifications.isEmpty())
        } finally {
            controller.destroy()
        }
    }

    private class PendingControlSocket : BluetoothClient.ControlSocket {
        val started = CountDownLatch(1)
        val closed = CountDownLatch(1)
        val closes = AtomicInteger()
        override val input = ByteArrayInputStream(byteArrayOf())
        override val output = ByteArrayOutputStream()

        override fun connect() {
            started.countDown()
            closed.await()
            throw IOException("test socket closed")
        }

        override fun close() {
            closes.incrementAndGet()
            closed.countDown()
        }
    }

    @Test
    @Config(sdk = [34, 35])
    fun notificationBelongsToOneSessionAndDisconnectStopsIt() {
        val app: android.app.Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        try {
            val address = "02:00:00:00:00:01"
            val device = requireNotNull(app.getSystemService(BluetoothManager::class.java)).adapter.getRemoteDevice(address)
            service.connect(device, 0, SavedTarget("QA laptop", address))
            val token = requireNotNull(service.target).token
            service.updateTargetName(1, SavedTarget("Other slot", address))
            assertEquals("QA laptop", service.target?.saved?.name)
            service.updateTargetName(0, SavedTarget("Updated laptop", address))
            val notifications = requireNotNull(app.getSystemService(NotificationManager::class.java))
            val posted = notifications.activeNotifications.single().notification
            assertTrue(posted.extras.getString(android.app.Notification.EXTRA_TITLE).orEmpty().contains("Updated laptop"))
            assertNotNull(posted.contentIntent)
            val action = shadowOf(posted.actions.single().actionIntent).savedIntent
            assertEquals(token, action.data?.schemeSpecificPart)
            val stale = Intent(action).setData(Uri.fromParts("clickpilot", "old-session", null))
            assertEquals(Service.START_NOT_STICKY, service.onStartCommand(stale, 0, 1))
            assertEquals(token, service.target?.token)
            service.onStartCommand(action, 0, 2)
            assertNull(service.target)
            assertTrue(notifications.activeNotifications.isEmpty())
        } finally {
            controller.destroy()
        }
    }
}
