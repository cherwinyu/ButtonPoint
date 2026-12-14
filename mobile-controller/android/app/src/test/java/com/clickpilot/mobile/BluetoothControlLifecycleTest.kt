package com.clickpilot.mobile

import android.content.Context
import android.content.Intent
import android.os.Looper
import com.clickpilot.mobile.control.ControlCoordinator
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit.MILLISECONDS
import java.util.concurrent.TimeUnit.SECONDS
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
@LooperMode(LooperMode.Mode.PAUSED)
class BluetoothControlLifecycleTest {
    @Test fun activityRestartAndRecreationKeepTheSameServiceGrant() {
        val app = RuntimeEnvironment.getApplication()
        app.getSharedPreferences("targets", Context.MODE_PRIVATE).edit()
            .putString("address0", ADDRESS)
            .putString("name0", "Desk")
            .putString("address1", "AA:BB:CC:DD:EE:02")
            .putString("name1", "Standby")
            .putInt("selected", 1)
            .commit()
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        val intent = Intent(app, RemoteSessionService::class.java)
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val coordinator = service.get().coordinator
        val computer = "AABBCCDDEE01"
        coordinator.connect(computer, "current socket", 1)
        val request = coordinator.request(computer, "idle").requestId!!
        coordinator.receiveCommit(request, 7, computer)
        coordinator.markLocalReady()
        val granted = coordinator.receiveComputerReady(request, 7).active
        val activity = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            val main = shadowOf(Looper.getMainLooper())
            main.idle()
            assertTrue(service.get().owns(activity.get()))
            assertEquals(granted, coordinator.snapshot().active)
            val first = activity.get()

            activity.pause().stop()
            assertFalse(service.get().owns(first))
            activity.restart().start().resume()
            main.idle()
            assertTrue(service.get().owns(first))
            assertEquals(granted, coordinator.snapshot().active)

            activity.recreate()
            main.idle()
            assertNotSame(first, activity.get())
            assertTrue(service.get().owns(activity.get()))
            assertEquals(granted, coordinator.snapshot().active)
            assertTrue(coordinator.admit(computer, 1, 7))
        } finally {
            activity.pause().stop().destroy()
            service.destroy()
        }
    }

    @Test fun disconnectClosesAPendingConnectAndStopsItsWorker() {
        client().use { client ->
            val coordinator = ControlCoordinator { 0L }
            val socket = Socket(blockConnect = true)
            val duplicate = AtomicInteger()
            client.connectControlTransport(ADDRESS, coordinator) { socket }
            assertTrue(socket.connectStarted.await(3, SECONDS))
            client.connectControlTransport("AABBCCDDEE01", coordinator) { duplicate.incrementAndGet(); Socket() }
            assertEquals(0, duplicate.get())
            client.disconnect()
            socket.assertClosed()
        }
    }

    @Test fun addressRemovalOnlyCancelsThatPendingConnect() {
        client().use { client ->
            val coordinator = ControlCoordinator { 0L }
            val removed = Socket(blockConnect = true)
            val retained = Socket(blockConnect = true)
            client.connectControlTransport(ADDRESS, coordinator) { removed }
            client.connectControlTransport("AA:BB:CC:DD:EE:02", coordinator) { retained }
            assertTrue(removed.connectStarted.await(3, SECONDS))
            assertTrue(retained.connectStarted.await(3, SECONDS))
            client.removeControlComputer(ADDRESS)
            removed.assertClosed()
            assertFalse(retained.closed.await(30, MILLISECONDS))
            client.disconnect()
            retained.assertClosed()
        }
    }

    @Test fun failedAndUnreadyConnectionsReleaseTheSocketAndPermitRetry() {
        client().use { client ->
            val coordinator = ControlCoordinator { 0L }
            val failed = Socket(failConnect = true)
            client.connectControlTransport(ADDRESS, coordinator) { failed }
            failed.assertClosed()

            val unready = Socket()
            client.connectControlTransport(ADDRESS, coordinator, timeoutMs = 800) { unready }
            assertTrue(unready.readStarted.await(3, SECONDS))
            assertTrue(unready.writeStarted.await(3, SECONDS))
            unready.assertClosed()
            assertFalse(client.controlReady(ADDRESS))

            val connectTimeout = Socket(blockConnect = true)
            client.connectControlTransport(ADDRESS, coordinator, timeoutMs = 800) { connectTimeout }
            assertTrue(connectTimeout.connectStarted.await(3, SECONDS))
            connectTimeout.assertClosed()
        }
    }

    private fun client() = BluetoothClient(object : BluetoothClient.Listener {
        override fun onStatus(status: String) = Unit
        override fun onMessage(message: JSONObject) = Unit
    })

    private class Socket(
        private val blockConnect: Boolean = false,
        private val failConnect: Boolean = false,
    ) : BluetoothClient.ControlSocket {
        val connectStarted = CountDownLatch(1)
        val readStarted = CountDownLatch(1)
        val writeStarted = CountDownLatch(1)
        val closed = CountDownLatch(1)
        private val connector = AtomicReference<Thread>()
        private val reader = AtomicReference<Thread>()
        private val writer = AtomicReference<Thread>()
        private val closes = AtomicInteger()

        override fun connect() {
            connector.set(Thread.currentThread())
            connectStarted.countDown()
            if (blockConnect) closed.await()
            if (blockConnect || failConnect) throw IOException("connect ended")
        }

        override val input = object : InputStream() {
            override fun read(): Int {
                reader.set(Thread.currentThread())
                readStarted.countDown()
                closed.await()
                return -1
            }
        }

        override val output = object : OutputStream() {
            override fun write(value: Int) {
                writer.set(Thread.currentThread())
                writeStarted.countDown()
                closed.await()
                throw IOException("closed")
            }
        }

        override fun close() {
            closes.incrementAndGet()
            closed.countDown()
        }

        fun assertClosed() {
            assertTrue(closed.await(4, SECONDS))
            listOfNotNull(connector.get(), reader.get(), writer.get()).forEach { worker ->
                worker.join(3_000)
                assertFalse(worker.isAlive)
            }
            assertEquals(1, closes.get())
        }
    }

    private companion object {
        const val ADDRESS = "AA:BB:CC:DD:EE:01"
    }
}
