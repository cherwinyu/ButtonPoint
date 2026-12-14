package com.clickpilot.mobile

import android.os.Looper
import com.clickpilot.mobile.control.ComputerStore
import com.clickpilot.mobile.control.ControlCoordinator
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
@LooperMode(LooperMode.Mode.PAUSED)
class ControlSwitchContinuationTest {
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

    private fun client() = BluetoothClient(object : BluetoothClient.Listener {
        override fun onStatus(status: String) = Unit
        override fun onMessage(message: JSONObject) = Unit
    })

    private class Peer : AutoCloseable {
        private val server = ServerSocket(0)
        private val phone = Socket("127.0.0.1", server.localPort)
        private val host = server.accept()
        private val input = DataInputStream(host.getInputStream())
        private val output = DataOutputStream(host.getOutputStream())

        val transport = object : BluetoothClient.ControlSocket {
            override fun connect() = Unit
            override val input get() = phone.getInputStream()
            override val output get() = phone.getOutputStream()
            override fun close() = phone.close()
        }

        fun ready() = send("""{"v":2,"type":"ready","session":"$SESSION","computerId":"$ID","displayName":"Desk","controlEpoch":0,"active":false,"admission":"accepting","admissionVersion":1,"profile":{"revision":0,"bindings":{}},"capabilities":{}}""")
        fun snapshot(state: String) = send("""{"v":2,"type":"snapshot","session":"$SESSION","seq":1,"receiverState":"$state","controlEpoch":2,"active":false,"admission":"accepting","admissionVersion":4}""")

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
