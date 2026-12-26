package com.clickpilot.mobile

import android.Manifest
import android.content.Intent
import android.os.Looper
import androidx.lifecycle.ViewModelProvider
import com.clickpilot.mobile.control.ComputerStore
import com.clickpilot.mobile.control.ControlCoordinator
import com.clickpilot.mobile.control.V2Phone
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
@LooperMode(LooperMode.Mode.PAUSED)
class ControlSwitchContinuationTest {
    @Test fun denialDuringAPauseReachesTheReturningPage() = denialWhileAway(stop = false)

    @Test fun denialAfterUnbindingReachesTheReturningPage() = denialWhileAway(stop = true)

    @Test fun cancelledRequestLeavesNoNoticeWhenThePageReturns() = denialWhileAway(stop = true, cancel = true)

    private fun denialWhileAway(stop: Boolean, cancel: Boolean = false) {
        val app: android.app.Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val desks = ComputerStore.add(emptyList(), ADDRESS, "Desk")
        app.getSharedPreferences("targets", android.content.Context.MODE_PRIVATE).edit()
            .putString("computers_schema2", ComputerStore.save(desks))
            .putString("viewed_computer_address", ADDRESS).commit()
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val intent = Intent(app, RemoteSessionService::class.java)
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.onBind(intent))
        val page = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            await { service.owns(page.get()) }
            Peer().use { peer ->
                assertTrue(service.requestControl(SavedTarget("Desk", ADDRESS)) {
                    service.client.connectControlTransport(ADDRESS, service.coordinator) { peer.transport }
                })
                assertNotNull(peer.receive("hello", 3_000))
                if (cancel) assertTrue(service.client.cancelOpeningControlSwitch())
                page.pause()
                if (stop) page.stop()
                assertFalse(service.owns(page.get()))
                peer.deny("unauthorized")
                await { !service.hasControlForeground() && peer.closed }
                assertNull(service.coordinator.snapshot().active)
                assertNull(service.client.controlSwitchOpening())
                if (stop) page.restart().start()
                page.resume()
                await { service.owns(page.get()) }
                val notice = ViewModelProvider(page.get())[ControlRetryNotice::class.java]
                if (cancel) assertNull(notice.resource)
                else assertEquals(R.string.control_authorization_required, notice.resource)
                assertFalse(service.client.hasControlConnections(listOf(ADDRESS)))
            }
        } finally {
            page.pause().stop().destroy()
            controller.destroy()
        }
    }

    @Test fun denialStaysVisibleWhenLinkClosureReachesTheUiBeforeTheConnectWorker() {
        val app: android.app.Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val phone = V2Phone(service.coordinator)
        service.client.attachControl(phone)
        val reportClosure = requireNotNull(phone.onControlState)
        val release = CountDownLatch(1)
        // Link.close posts the state change before waking awaitReady. Let the
        // main thread process that callback first, as on a fast denial.
        phone.onControlState = { computer, generation ->
            reportClosure(computer, generation)
            release.await(5, TimeUnit.SECONDS)
        }
        val notifications = mutableListOf<String>()
        try {
            service.attach(object : BluetoothClient.Listener {
                override fun onStatus(status: String) { notifications.add(status) }
                override fun onMessage(message: JSONObject) {
                    if (message.optString("type") == "control_connect_failed") {
                        notifications.add(message.getString("code"))
                    }
                }
            })
            notifications.clear()
            Peer().use { peer ->
                assertTrue(service.requestControl(SavedTarget("Desk", ADDRESS)) {
                    service.client.connectControlTransport(ADDRESS, service.coordinator) { peer.transport }
                })
                assertNotNull(peer.receive("hello", 3_000))
                peer.deny("unauthorized")
                await { "unauthorized" in notifications }
                release.countDown()
                await { !service.hasControlForeground() }
                assertEquals(listOf("disconnected", "unauthorized"), notifications)
                assertFalse(service.client.hasControlConnections(listOf(ADDRESS)))
                assertNull(service.client.controlSwitchOpening())
            }
        } finally {
            release.countDown()
            controller.destroy()
        }
    }

    @Test fun onlyAValidatedDenialForThePendingSwitchExplainsHowToRetry() {
        for (code in listOf("unauthorized", "capacity_exceeded", "capability_insufficient", "unknown_peer_text", null)) {
            val messages = mutableListOf<JSONObject>()
            client { messages.add(it) }.use { client ->
                val coordinator = ControlCoordinator { 0L }
                Peer().use { peer ->
                    client.connectControlTransport(ADDRESS, coordinator) { peer.transport }
                    assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                    assertEquals("hello", peer.receive("hello", 3_000)?.getString("type"))
                    peer.deny(code)
                    await { messages.any { it.optString("type") == "control_connect_failed" } }
                    val failure = messages.single { it.optString("type") == "control_connect_failed" }
                    if (code == "unknown_peer_text" || code == null) {
                        assertFalse(failure.has("code"))
                    } else {
                        assertEquals(code, failure.optString("code"))
                    }
                    assertNull(client.controlSwitchOpening())
                    assertFalse(client.controlReady(ADDRESS))
                    assertNull(coordinator.snapshot().active)
                    assertNull(coordinator.snapshot().requestId)
                }
            }
        }
    }

    @Test fun cancellingBeforeADenialSuppressesTheFailureNotice() {
        val messages = mutableListOf<JSONObject>()
        client { messages.add(it) }.use { client ->
            val coordinator = ControlCoordinator { 0L }
            Peer().use { peer ->
                client.connectControlTransport(ADDRESS, coordinator) { peer.transport }
                assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                assertEquals("hello", peer.receive("hello", 3_000)?.getString("type"))
                assertTrue(client.cancelOpeningControlSwitch())
                peer.deny("unauthorized")
                await { messages.isNotEmpty() && !client.hasControlConnections(listOf(ADDRESS)) }
                assertTrue(messages.all { it.optString("type") == "control_state" && !it.has("code") })
                assertNull(coordinator.snapshot().active)
            }
        }
    }

    @Test fun retryDuringACancelledHandshakeOpensANewSocketForTheSameComputer() {
        val messages = mutableListOf<JSONObject>()
        client { messages.add(it) }.use { client ->
            val coordinator = ControlCoordinator { 0L }
            Peer().use { old ->
                Peer().use { fresh ->
                    client.connectControlTransport(ADDRESS, coordinator) { old.transport }
                    assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                    assertNotNull(old.receive("hello", 3_000))
                    assertTrue(client.cancelControlRequest())
                    assertFalse(client.requestControlWhenReady(coordinator, ADDRESS))

                    var opened = false
                    client.connectControlTransport(ID, coordinator) {
                        opened = true
                        fresh.transport
                    }
                    assertTrue("retry must not inherit the first handshake deadline", opened)
                    assertTrue(old.closed)
                    assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                    assertNotNull(fresh.receive("hello", 3_000))
                    // Deliver the old socket's close while the new switch is still opening.
                    shadowOf(Looper.getMainLooper()).idle()
                    assertEquals(ID, client.controlSwitchOpening())
                    fresh.ready()
                    fresh.snapshot("idle")
                    await { coordinator.snapshot().requestId != null }
                    assertNotNull(fresh.receive("control_request", 2_000))
                    assertNull(fresh.receive("control_request", 250))
                    assertTrue(messages.none { it.optString("type") == "control_connect_failed" })
                }
            }
        }
    }

    @Test fun queuedDenialCannotCancelANewAttemptForTheSameComputer() {
        val messages = mutableListOf<JSONObject>()
        client { messages.add(it) }.use { client ->
            val coordinator = ControlCoordinator { 0L }
            Peer().use { old ->
                client.connectControlTransport(ADDRESS, coordinator) { old.transport }
                assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                assertEquals("hello", old.receive("hello", 3_000)?.getString("type"))
                old.deny("unauthorized")
                // Keep the UI looper paused until a replacement owns the switch.
                val deadline = System.nanoTime() + 3_000_000_000L
                while (client.hasControlConnections(listOf(ADDRESS)) && System.nanoTime() < deadline) {
                    Thread.sleep(10)
                }
                assertFalse(client.hasControlConnections(listOf(ADDRESS)))
            }
            Peer().use { fresh ->
                client.connectControlTransport(ADDRESS, coordinator) { fresh.transport }
                assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                assertEquals("hello", fresh.receive("hello", 3_000)?.getString("type"))
                shadowOf(Looper.getMainLooper()).idle()
                assertEquals(ID, client.controlSwitchOpening())
                fresh.ready()
                fresh.snapshot("idle")
                await { coordinator.snapshot().requestId != null }
                assertTrue(messages.none { it.optString("type") == "control_connect_failed" })
            }
        }
    }

    @Test fun denialEndsTheForegroundAttemptAndARetryRequiresANewHandshake() {
        val app: android.app.Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val failures = mutableListOf<String>()
        val target = SavedTarget("Desk", ADDRESS)
        fun open(peer: Peer) {
            assertTrue(service.requestControl(target) {
                service.client.connectControlTransport(ADDRESS, service.coordinator) { peer.transport }
            })
            assertEquals("hello", peer.receive("hello", 3_000)?.getString("type"))
        }
        try {
            service.attach(object : BluetoothClient.Listener {
                override fun onStatus(status: String) = Unit
                override fun onMessage(message: JSONObject) {
                    if (message.optString("type") == "control_connect_failed") failures.add(message.optString("code"))
                }
            })
            Peer().use { peer ->
                open(peer)
                peer.deny("unauthorized")
                await { !service.hasControlForeground() && failures.isNotEmpty() }
                assertNull(service.coordinator.snapshot().active)
                assertNull(service.client.controlSwitchOpening())
            }
            Peer().use { peer ->
                open(peer)
                peer.ready()
                await { service.client.controlReady(ADDRESS) }
                assertNull(service.coordinator.snapshot().requestId)
                peer.snapshot("idle")
                await { service.coordinator.snapshot().requestId != null }
                assertTrue(peer.receive("control_request", 2_000) != null)
                assertEquals(listOf("unauthorized"), failures)
            }
        } finally {
            controller.destroy()
        }
    }

    @Test fun singleClickWaitsForTheMatchingAuthoritativeSnapshot() {
        client().use { client ->
            val coordinator = ControlCoordinator { 0L }
            Peer().use { peer ->
                client.connectControlTransport(ADDRESS, coordinator) { peer.transport }
                assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                assertTrue(client.requestControlWhenReady(coordinator, ID))
                assertEquals("hello", peer.receive("hello", 3_000)?.getString("type"))
                peer.ready()
                await { client.controlReady(ADDRESS) }
                assertNull(peer.receive("control_request", 300))
                assertEquals(ID, client.controlSwitchOpening())
                peer.snapshot("busy")
                await { coordinator.snapshot().requestId != null }
                val request = requireNotNull(peer.receive("control_request", 2_000))
                assertEquals("busy", request.getString("receiverState"))
                assertEquals(4, request.getInt("admissionVersion"))
                assertEquals(2, request.getInt("controlEpoch"))
                assertEquals(request.getString("requestId"), coordinator.snapshot().requestId)
                assertEquals(ControlCoordinator.Phase.AWAITING, coordinator.snapshot().phase)
                assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                assertNull(peer.receive("control_request", 250))
            }
        }
    }

    @Test fun cancellingBeforeSnapshotDoesNotReviveTheRequest() {
        client().use { client ->
            val coordinator = ControlCoordinator { 0L }
            Peer().use { peer ->
                client.connectControlTransport(ADDRESS, coordinator) { peer.transport }
                assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                assertEquals("hello", peer.receive("hello", 3_000)?.getString("type"))
                peer.ready()
                await { client.controlReady(ADDRESS) }
                assertTrue(client.cancelOpeningControlSwitch())
                peer.snapshot("idle")
                await { client.controlReceiverState(ADDRESS) == "idle" }
                assertNull(peer.receive("control_request", 250))
                assertNull(coordinator.snapshot().requestId)
                var reopened = false
                client.connectControlTransport(ADDRESS, coordinator) {
                    reopened = true
                    peer.transport
                }
                assertFalse(reopened)
                assertFalse(peer.closed)
                assertTrue(client.requestControlWhenReady(coordinator, ADDRESS))
                assertTrue(peer.receive("control_request", 2_000) != null)
                assertFalse(client.cancelOpeningControlSwitch())
            }
        }
    }

    @Test fun perComputerSendKeySurvivesAddressChangeRenameAndRoundTrip() {
        val added = ComputerStore.add(ComputerStore.add(emptyList(), ADDRESS, "First"), "AA:BB:CC:DD:EE:02", "Second")
        val updated = ComputerStore.setSendWithCtrl(added, ID, true)
        val moved = ComputerStore.changeAddress(updated, ADDRESS, "AA:BB:CC:DD:EE:03")
        val renamed = ComputerStore.rename(moved, "AA:BB:CC:DD:EE:03", "New name")
        val restored = ComputerStore.read(ComputerStore.save(renamed))
        assertEquals("New name", restored[0].alias)
        assertTrue(restored[0].sendWithCtrl)
        assertFalse(restored[1].sendWithCtrl)
    }

    @Test fun standbyReadyCannotOverwriteTheActiveOrLegacyMappings() {
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val active = ControlCoordinator.Active(ID, 3, 7, "active link")
        fun ready(computer: String?, generation: Int, revision: Int, mapped: String): JSONObject {
            val data = JSONObject().put("revision", revision)
                .put("bindings", JSONObject().put("keyboard.enter", mapped))
            return JSONObject().put("type", "ready").put("profile", data).apply {
                if (computer != null) put("computerId", computer).put("connectionGeneration", generation)
            }
        }
        try {
            service.onMessage(ready(null, 0, 9, "keyboard.escape"))
            service.onMessage(ready(ID, 7, 3, "keyboard.enter"))
            service.onMessage(ready("AABBCCDDEE02", 8, 10, "keyboard.backspace"))
            service.onMessage(ready(ID, 6, 99, "keyboard.escape"))
            assertEquals(3, service.profileFor(active).revision)
            assertTrue(service.profileFor(active).permitsLiteral("keyboard.enter"))
            assertEquals(9, service.profileFor(null).revision)
            assertEquals("keyboard.escape", service.profileFor(null).bindings["keyboard.enter"])
            assertEquals(-1, service.profileFor(active.copy(generation = 8)).revision)
        } finally {
            controller.destroy()
        }
    }

    private fun await(check: () -> Boolean) {
        val deadline = System.nanoTime() + 3_000_000_000L
        do {
            shadowOf(Looper.getMainLooper()).idle()
            if (check()) return
            Thread.sleep(10)
        } while (System.nanoTime() < deadline)
        assertTrue(check())
    }

    private fun client(receive: (JSONObject) -> Unit = {}) = BluetoothClient(object : BluetoothClient.Listener {
        override fun onStatus(status: String) = Unit
        override fun onMessage(message: JSONObject) = receive(message)
    })

    private class Peer : AutoCloseable {
        private val server = ServerSocket(0)
        private val phone = Socket("127.0.0.1", server.localPort)
        private val host = server.accept()
        private val input = DataInputStream(host.getInputStream())
        private val output = DataOutputStream(host.getOutputStream())
        val closed: Boolean get() = phone.isClosed

        val transport = object : BluetoothClient.ControlSocket {
            override fun connect() = Unit
            override val input get() = phone.getInputStream()
            override val output get() = phone.getOutputStream()
            override fun close() = phone.close()
        }

        fun ready() = send("""{"v":2,"type":"ready","session":"$SESSION","computerId":"$ID","displayName":"Desk","controlEpoch":0,"active":false,"admission":"accepting","admissionVersion":1,"profile":{"revision":0,"bindings":{}},"capabilities":{}}""")
        fun snapshot(state: String) = send("""{"v":2,"type":"snapshot","session":"$SESSION","seq":1,"receiverState":"$state","controlEpoch":2,"active":false,"admission":"accepting","admissionVersion":4}""")

        fun deny(code: String?) {
            val frame = JSONObject().put("v", 2).put("type", "denied")
            if (code == null) frame.put("code", "unauthorized").put("session", SESSION)
            else frame.put("code", code)
            send(frame.toString())
        }

        private fun send(value: String) {
            val bytes = value.toByteArray()
            output.writeInt(bytes.size)
            output.write(bytes)
            output.flush()
        }

        fun receive(type: String, timeoutMs: Int): JSONObject? {
            val deadline = System.nanoTime() + timeoutMs.toLong() * 1_000_000L
            while (System.nanoTime() < deadline) {
                host.soTimeout = ((deadline - System.nanoTime()) / 1_000_000L).toInt().coerceAtLeast(1)
                val size = try { input.readInt() } catch (_: SocketTimeoutException) { return null }
                val payload = ByteArray(size)
                input.readFully(payload)
                val message = JSONObject(payload.toString(Charsets.UTF_8))
                if (message.getString("type") == type) return message
            }
            return null
        }

        override fun close() {
            phone.close()
            host.close()
            server.close()
        }
    }

    private companion object {
        const val ADDRESS = "AA:BB:CC:DD:EE:01"
        const val ID = "AABBCCDDEE01"
        const val SESSION = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
}
