package com.clickpilot.mobile.control

import android.app.Application
import android.os.Looper
import androidx.compose.runtime.MutableState
import com.clickpilot.mobile.BluetoothClient
import com.clickpilot.mobile.VoiceEndSummary
import java.security.MessageDigest
import com.clickpilot.mobile.CaptureLease
import com.clickpilot.mobile.MainActivity
import com.clickpilot.mobile.PcmCapture
import com.clickpilot.mobile.PcmCaptureInput
import com.clickpilot.mobile.RemoteSessionService
import com.clickpilot.mobile.VoiceHostReceipts
import org.json.JSONObject
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.InputStream
import java.io.OutputStream
import java.net.ServerSocket
import java.net.Socket
import java.nio.ByteBuffer
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

/**
 * Page receipts and the v2 writer use the production callbacks.
 * The capture source is a test double; this is not a microphone run.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [28])
class ProductionPathTest {
    @Test fun pageCallbackStartsControlledCaptureAndDropsAStaleReceipt() {
        val created = AtomicInteger()
        val capture = PcmCapture(
            RuntimeEnvironment.getApplication(),
            CaptureLease(AtomicReference()),
            {
                created.incrementAndGet()
                ControlledInput { 320 }
            },
        )
        val readyResults = mutableListOf<Boolean>()
        val seen = mutableListOf<String>()
        lateinit var client: BluetoothClient
        client = BluetoothClient(object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: JSONObject) {
                seen += message.optString("type")
                if (message.optString("type") != "voice_ready") return
                readyResults += VoiceHostReceipts.onReady(
                    message, client, capture, message.optString("request"),
                    true, true, true, client.controlGeneration(),
                    {}, { true }, { _, _ -> }, false, null, null, null,
                )
            }
        })
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        client.setInputEnabled(true)
        client.attachControl(phone)
        val link = arm(phone, "010101010101", JSONObject().put("voice", true).put("voice_streaming_v2", false))
        try {
            val generation = client.controlGeneration()
            check(generation != null)
            val stale = JSONObject()
                .put("type", "voice_ready")
                .put("request", "rec-1")
                .put("computerId", "010101010101")
                .put("connectionGeneration", generation + 1)
            check(!VoiceHostReceipts.onReady(
                stale, client, capture, "rec-1", true, true, true, generation,
                {}, { true }, { _, _ -> }, false, null, null, null,
            ))
            check(created.get() == 0)
            check(!phone.streamingCapable)
            check(client.voiceStart("rec-1", "general"))
            val batch = readUntil(link.remoteIn) { it.contains("\"type\":\"voice_start\"") }
            check(!batch.contains("\"mode\"")) { batch }
            link.send("""{"v":2,"type":"voice_ready","request":"rec-1","computerId":"010101010101"}""")
            idle()
            check(readyResults == listOf(true)) { readyResults.toString() }
            val started = System.currentTimeMillis() + 1_000
            while (created.get() == 0 && System.currentTimeMillis() < started) Thread.sleep(20)
            check(created.get() == 1) { "controlled source was not opened; busy=${capture.isBusy()}" }
            capture.cancel()
            check(client.pendingVoiceRequest() == "rec-1")
            check(!client.isStreamingVoice("rec-1"))
            link.send("""{"v":2,"type":"voice_done","request":"rec-1","computerId":"010101010101"}""")
            idle()
            check(seen.contains("voice_done"))
            check(client.pendingVoiceRequest() == null)
            check(client.voiceStart("rec-fail", "general"))
            link.send("""{"v":2,"type":"voice_error","request":"rec-fail","computerId":"010101010101","code":"failed"}""")
            idle()
            check(seen.contains("voice_error"))
            check(created.get() == 1)
            check(client.pendingVoiceRequest() == null)
            capture.cancel()
        } finally {
            link.close()
            phone.closeAll()
        }
    }

    @Test fun blurDropsADequeuedActionAndAnOldTouchMissesTheNewTarget() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        phone.setInputEnabled(true)
        val left = arm(phone, "010101010101")
        var right: Armed? = null
        try {
            phone.beforeCommit = { phone.setInputEnabled(false) }
            check(phone.sendAction("keyboard.escape"))
            Thread.sleep(250)
            check(readAvailable(left.remoteIn).none { it.contains("keyboard.escape") })
            phone.beforeCommit = null
            phone.setInputEnabled(true)
            val token = phone.beginTouch()
            check(token != null)
            phone.endTouch(token)
            check(!phone.move(4, 0, token))
            check(!phone.scroll(1, 0, token))
            val held = phone.beginTouch()
            check(held != null)
            val entered = CountDownLatch(1)
            val release = CountDownLatch(1)
            phone.beforePoll = {
                entered.countDown()
                release.await(2, TimeUnit.SECONDS)
                phone.beforePoll = null
            }
            check(entered.await(2, TimeUnit.SECONDS))
            check(phone.move(1, 0, held))
            check(phone.move(1, 0, held))
            phone.beforePoll = null
            coordinator.disconnect("010101010101", phone.linkFor("010101010101")!!.generation)
            right = arm(phone, "020202020202")
            release.countDown()
            Thread.sleep(250)
            val moved = readAvailable(left.remoteIn) + readAvailable(right.remoteIn)
            check(moved.none { it.contains("\"type\":\"move\"") || it.contains("\"type\":\"scroll\"") }) { moved.toString() }
            check(!phone.move(9, 0, held))
            phone.setInputEnabled(true)
            check(phone.sendAction("keyboard.enter"))
            val enteredFrame = readUntil(right.remoteIn) { it.contains("keyboard.enter") }
            val started = System.nanoTime()
            check(phone.sendAction("keyboard.tab"))
            val tab = readUntil(right.remoteIn) { it.contains("keyboard.tab") }
            val elapsedMs = (System.nanoTime() - started) / 1_000_000
            check(elapsedMs < 80) { "writer woke after ${elapsedMs}ms\n$enteredFrame\n$tab" }
        } finally {
            left.close()
            right?.close()
            phone.closeAll()
        }
    }

    @Test fun continuousMotionMergesBeforeTheWriterSendsIt() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        phone.setInputEnabled(true)
        val link = arm(phone, "010101010101")
        try {
            val entered = CountDownLatch(1)
            val release = CountDownLatch(1)
            phone.beforePoll = {
                entered.countDown()
                release.await(2, TimeUnit.SECONDS)
                phone.beforePoll = null
            }
            check(entered.await(2, TimeUnit.SECONDS))
            val token = phone.beginTouch()
            check(token != null)
            check(phone.move(1, 0, token))
            check(phone.move(1, 0, token))
            release.countDown()
            val frame = readUntil(link.remoteIn) { it.contains("\"type\":\"move\"") }
            check(frame.contains("\"dx\":2")) { frame }
            check(frame.contains("\"dy\":0")) { frame }
            check(phone.move(3, 0, token))
            val second = readUntil(link.remoteIn) { it.contains("\"dx\":3") }
            check(second.contains("\"dx\":3")) { second }
        } finally {
            link.close()
            phone.closeAll()
        }
    }

    @Test fun savedAliasRoundTripsNewlineAndTabThroughAnIndependentParser() {
        val alias = "A\nB\tC"
        val saved = ComputerStore.save(ComputerStore.add(emptyList(), "AA:BB:CC:DD:EE:12", alias))
        val independent = JSONObject(saved)
        check(independent.getJSONArray("computers").getJSONObject(0).getString("alias") == alias)
        check(ComputerStore.read(saved)[0].alias == alias)
        val raw = "{\"schema\":2,\"computers\":[{\"address\":\"AA:BB:CC:DD:EE:10\",\"alias\":\"bad\nline\",\"order\":0,\"sendWithCtrl\":false}]}"
        val kept = ComputerStore.save(ComputerStore.add(emptyList(), "AA:BB:CC:DD:EE:10", "Home"))
        check(ComputerStore.accept(kept, raw) == kept)
        check(ComputerStore.migrate(emptyMap(), """{"schema":2,"computers":[""").computersJson == """{"schema":2,"computers":[""")
    }

    @Test fun streamingModeAndPageCapabilitiesStayWithTheComputerThatDeclaredThem() {
        val service = Robolectric.buildService(RemoteSessionService::class.java).create().get()
        val phone = V2Phone(service.coordinator)
        service.client.attachControl(phone)
        service.client.setInputEnabled(true)
        val leftId = "010101010101"
        val rightId = "020202020202"
        val leftCaps = JSONObject().put("voice", true).put("drag", true).put("voice_streaming_v2", true)
        val rightCaps = JSONObject().put("voice", false).put("drag", false).put("voice_streaming_v2", false)
        val left = arm(phone, leftId, leftCaps)
        val right = openReady(phone, rightId, rightCaps)
        try {
            idle()
            check(phone.streamingCapable)
            check(phone.linkFor(leftId)!!.session.voiceStreaming)
            check(!phone.linkFor(rightId)!!.session.voiceStreaming)
            val leftGeneration = phone.linkFor(leftId)!!.generation
            val rightGeneration = phone.linkFor(rightId)!!.generation
            check(service.storedCapabilities(leftId, leftGeneration)!!.opt("voice_streaming_v2") == true)
            check(service.storedCapabilities(rightId, rightGeneration)!!.optBoolean("voice") == false)
            check(service.client.voiceStart("rec-stream", "general"))
            val streaming = readUntil(left.remoteIn) { it.contains("rec-stream") }
            check(streaming.contains("\"mode\":\"streaming_v2\"")) { streaming }
            val activity = Robolectric.buildActivity(MainActivity::class.java).create().get()
            val type = MainActivity::class.java
            type.getDeclaredField("foreground").apply { isAccessible = true }.setBoolean(activity, true)
            type.getDeclaredField("client").apply { isAccessible = true }.set(activity, service.client)
            val serviceState = type.getDeclaredField("service\$delegate").apply { isAccessible = true }
            @Suppress("UNCHECKED_CAST")
            (serviceState.get(activity) as MutableState<RemoteSessionService?>).value = service
            val voiceState = type.getDeclaredField("voiceCapable\$delegate").apply { isAccessible = true }
            @Suppress("UNCHECKED_CAST")
            val voice = voiceState.get(activity) as MutableState<Boolean>
            activity.onMessage(JSONObject().put("type", "ready").put("computerId", leftId)
                .put("connectionGeneration", leftGeneration).put("capabilities", leftCaps))
            check(voice.value)
            activity.onMessage(JSONObject().put("type", "ready").put("computerId", rightId)
                .put("connectionGeneration", rightGeneration).put("capabilities", rightCaps))
            check(voice.value)
            service.coordinator.disconnect(leftId, leftGeneration)
            takeControl(phone, right, rightId)
            idle()
            check(!phone.streamingCapable)
            activity.onMessage(JSONObject().put("type", "ready").put("computerId", rightId)
                .put("connectionGeneration", rightGeneration).put("capabilities", rightCaps))
            check(!voice.value)
            activity.onMessage(JSONObject().put("type", "ready").put("computerId", leftId)
                .put("connectionGeneration", leftGeneration).put("capabilities", leftCaps))
            check(!voice.value)
        } finally {
            left.close()
            right.close()
            phone.closeAll()
        }
    }

    @Test fun blurDropsARevivedActionButStillWritesTheMatchingCancel() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        val client = BluetoothClient(object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: JSONObject) = Unit
        })
        client.attachControl(phone)
        client.setInputEnabled(true)
        val link = arm(phone, "010101010101", JSONObject().put("voice", true).put("voice_streaming_v2", true))
        try {
            phone.beforeCommit = {
                phone.setInputEnabled(false)
                phone.setInputEnabled(true)
            }
            check(phone.sendAction("keyboard.escape"))
            Thread.sleep(250)
            check(readAvailable(link.remoteIn).none { it.contains("keyboard.escape") })
            phone.beforeCommit = null
            phone.setInputEnabled(true)
            check(phone.sendAction("keyboard.enter"))
            check(readUntil(link.remoteIn) { it.contains("keyboard.enter") }.contains("keyboard.enter"))
            check(client.voiceStart("rec-blur", "general"))
            check(readUntil(link.remoteIn) { it.contains("\"type\":\"voice_start\"") }.contains("streaming_v2"))
            client.setInputEnabled(false)
            val cancel = readUntil(link.remoteIn) { it.contains("\"type\":\"voice_cancel\"") }
            check(cancel.contains("rec-blur"))
            check(!client.sendAction("keyboard.tab"))
        } finally {
            link.close()
            phone.closeAll()
            client.close()
        }
    }

    @Test fun bluetoothTouchpadEndsAndCancelsThroughTheClient() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        val client = BluetoothClient(object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: JSONObject) = Unit
        })
        client.attachControl(phone)
        client.setInputEnabled(true)
        val link = arm(phone, "010101010101")
        try {
            val token = client.beginTouchpadGesture()
            check(token != null)
            check(client.move(1, 0, token))
            check(readUntil(link.remoteIn) { it.contains("\"dx\":1") }.contains("\"type\":\"move\""))
            client.endTouchpadGesture(token, segmentOnly = true)
            check(client.move(2, 0, token))
            check(readUntil(link.remoteIn) { it.contains("\"dx\":2") }.contains("\"type\":\"move\""))
            client.endTouchpadGesture(token)
            check(!client.move(4, 0, token))
            check(!client.scroll(1, 0, token))
            val again = client.beginTouchpadGesture()
            check(again != null)
            client.cancelMotion()
            check(!client.move(5, 0, again))
            check(!client.scroll(1, 0, again))
        } finally {
            link.close()
            phone.closeAll()
            client.close()
        }
    }

    @Test fun v2VoiceEndKeepsTheCaptureSummaryAndFrameIdentity() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        val client = BluetoothClient(object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: JSONObject) = Unit
        })
        client.attachControl(phone)
        client.setInputEnabled(true)
        val link = arm(phone, "010101010101", JSONObject().put("voice", true).put("voice_streaming_v2", true))
        try {
            check(client.voiceStart("rec-ledger", "general"))
            check(readUntil(link.remoteIn) { it.contains("\"mode\":\"streaming_v2\"") }.contains("voice_start"))
            link.send("""{"v":2,"type":"voice_ready","request":"rec-ledger","mode":"streaming_v2"}""")
            idle()
            val pcm = byteArrayOf(1, 0, 3, 0)
            check(client.voiceData("rec-ledger", pcm))
            val data = readUntil(link.remoteIn) { it.contains("\"type\":\"voice_data\"") }
            check(data.contains("\"frame_seq\":0")) { data }
            check(data.contains("\"sample_offset\":0")) { data }
            check(data.contains("\"sample_count\":2")) { data }
            val hash = MessageDigest.getInstance("SHA-256").digest(pcm)
                .joinToString("") { "%02x".format(it.toInt() and 255) }
            val wrong = VoiceEndSummary(1, 2, "0".repeat(64), 2, "audio_timestamp")
            check(!client.voiceEnd("rec-ledger", wrong))
            check(readUntil(link.remoteIn) { it.contains("\"type\":\"voice_cancel\"") }.contains("rec-ledger"))
            check(client.voiceStart("rec-ledger-ok", "general"))
            check(readUntil(link.remoteIn) { it.contains("rec-ledger-ok") }.contains("voice_start"))
            link.send("""{"v":2,"type":"voice_ready","request":"rec-ledger-ok","mode":"streaming_v2"}""")
            idle()
            check(client.voiceData("rec-ledger-ok", pcm))
            check(readUntil(link.remoteIn) { it.contains("rec-ledger-ok") }.contains("voice_data"))
            val summary = VoiceEndSummary(1, 2, hash, 2, "audio_timestamp")
            check(client.voiceEnd("rec-ledger-ok", summary))
            val end = readUntil(link.remoteIn) { it.contains("\"type\":\"voice_end\"") }
            check(end.contains("\"frame_count\":1")) { end }
            check(end.contains("\"total_samples\":2")) { end }
            check(end.contains("\"source_cutoff_samples\":2")) { end }
            check(end.contains(hash)) { end }
        } finally {
            link.close()
            phone.closeAll()
            client.close()
        }
    }

    @Test fun capabilityRefreshAndVoiceRequestCeilingKeepTheCurrentOwner() {
        val coordinator = ControlCoordinator { System.currentTimeMillis() }
        val phone = V2Phone(coordinator)
        phone.setInputEnabled(true)
        val computer = "010101010101"
        val active = arm(phone, computer, JSONObject().put("voice", false))
        val standby = openReady(phone, "020202020202")
        try {
            val owner = coordinator.snapshot().active
            val link = checkNotNull(phone.activeLink())
            fun snapshot(streaming: Boolean, owns: Boolean = false): String =
                JSONObject()
                    .put("v", 2).put("type", "snapshot")
                    .put("receiverState", if (owns) "self" else "idle").put("controlEpoch", if (owns) 3 else 0)
                    .put("active", owns).put("connectionId", if (owns) "connection-3" else "")
                    .put("admission", "accepting").put("admissionVersion", 1)
                    .put("capabilities", JSONObject().put("voice", true).put("voice_streaming_v2", streaming))
                    .toString()
            standby.send(snapshot(true))
            awaitCondition { checkNotNull(phone.linkFor("020202020202")).session.voiceStreaming }
            check(!phone.streamingCapable)
            active.send(snapshot(true, owns = true))
            awaitCondition { phone.streamingCapable }
            active.send(snapshot(false, owns = true))
            awaitCondition { !phone.streamingCapable }
            repeat(1023) { link.usedVoiceRequests.add("used-$it") }
            check(!phone.voiceStart("used-0"))
            check(phone.voiceStart("request-at-limit"))
            readUntil(active.remoteIn) { it.contains("request-at-limit") }
            active.send("""{"v":2,"type":"voice_done","request":"request-at-limit"}""")
            awaitCondition { link.voiceRequest == null }
            check(!phone.voiceStart("over-limit"))
            check(link.usedVoiceRequests.size == 1024)
            check(coordinator.snapshot().active == owner)
        } finally {
            active.close()
            standby.close()
            phone.closeAll()
        }
    }

    private fun awaitCondition(condition: () -> Boolean) {
        val deadline = System.currentTimeMillis() + 3_000
        while (!condition() && System.currentTimeMillis() < deadline) Thread.sleep(10)
        check(condition())
    }

    @Test fun invalidHostEnvelopeRetiresOnlyItsTransport() {
        val phone = V2Phone(ControlCoordinator { System.currentTimeMillis() })
        val activeComputer = "010101010101"
        val standbyComputer = "020202020202"
        val active = arm(phone, activeComputer)
        val standby = openReady(phone, standbyComputer)
        try {
            writeFrame(standby.remoteOut, """{"v":2,"type":"snapshot","receiverState":"busy","controlEpoch":5,"admissionVersion":1}""")
            val deadline = System.currentTimeMillis() + 3_000
            while (phone.linkFor(standbyComputer) != null && System.currentTimeMillis() < deadline) {
                Thread.sleep(10)
            }
            check(phone.linkFor(standbyComputer) == null)
            check(phone.activeLink()?.session?.computerId == activeComputer)
            check(phone.activeLink()?.requestFromSnapshot() != null)
        } finally {
            active.close()
            standby.close()
            phone.closeAll()
        }
    }

    @Test fun otherComputerCannotFailTheRequestedTransaction() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        val leftId = "010101010101"
        val rightId = "020202020202"
        val left = openReady(phone, leftId)
        val right = openReady(phone, rightId)
        try {
            check(phone.linkFor(rightId)?.requestFromSnapshot() != null)
            val request = JSONObject(readUntil(right.remoteIn) { it.contains("\"type\":\"control_request\"") })
                .getString("requestId")
            val fromLeft = CountDownLatch(1)
            val fromRight = CountDownLatch(1)
            phone.onControlState = { computer, _ ->
                if (computer == leftId) fromLeft.countDown()
                if (computer == rightId) fromRight.countDown()
            }
            val result = """{"v":2,"type":"control_result","requestId":"$request","result":"failed","controlEpoch":0,"active":false,"code":"state_changed"}"""
            left.send(result)
            check(fromLeft.await(3, TimeUnit.SECONDS))
            check(coordinator.snapshot().phase == ControlCoordinator.Phase.PROCEEDING)
            right.send(result)
            check(fromRight.await(3, TimeUnit.SECONDS))
            check(coordinator.snapshot().phase == ControlCoordinator.Phase.FAILED)
            check(coordinator.snapshot().code == "state_changed")
            check(coordinator.snapshot().active == null)
        } finally {
            left.close()
            right.close()
            phone.closeAll()
        }
    }

    @Test fun replacedConnectionReplaysReadyOnlyAfterItBecomesActive() {
        val service = Robolectric.buildService(RemoteSessionService::class.java).create().get()
        val phone = V2Phone(service.coordinator)
        service.client.attachControl(phone)
        service.client.setInputEnabled(true)
        val computer = "010101010101"
        val oldCaps = JSONObject().put("voice", true).put("drag", true).put("voice_streaming_v2", true)
        val newCaps = JSONObject().put("voice", false).put("drag", false).put("voice_streaming_v2", false)
        val first = arm(phone, computer, oldCaps)
        val activity = Robolectric.buildActivity(MainActivity::class.java).create().get()
        val type = MainActivity::class.java
        type.getDeclaredField("foreground").apply { isAccessible = true }.setBoolean(activity, true)
        type.getDeclaredField("client").apply { isAccessible = true }.set(activity, service.client)
        val serviceState = type.getDeclaredField("service\$delegate").apply { isAccessible = true }
        @Suppress("UNCHECKED_CAST")
        (serviceState.get(activity) as MutableState<RemoteSessionService?>).value = service
        val voiceState = type.getDeclaredField("voiceCapable\$delegate").apply { isAccessible = true }
        @Suppress("UNCHECKED_CAST")
        val voice = voiceState.get(activity) as MutableState<Boolean>
        service.attach(activity)
        idle()
        val oldGeneration = phone.linkFor(computer)!!.generation
        check(service.coordinator.snapshot().active!!.generation == oldGeneration)
        check(voice.value)
        val interim = openReady(phone, computer, newCaps)
        idle()
        val interimGeneration = phone.linkFor(computer)!!.generation
        check(service.storedCapabilities(computer, oldGeneration)?.optBoolean("voice") == true)
        check(service.storedCapabilities(computer, interimGeneration)?.optBoolean("voice") == false)
        val second = openReady(phone, computer, newCaps)
        idle()
        val newGeneration = phone.linkFor(computer)!!.generation
        check(newGeneration != oldGeneration)
        check(service.storedCapabilities(computer, interimGeneration) == null)
        check(service.storedCapabilities(computer, oldGeneration)?.optBoolean("voice") == true)
        check(service.coordinator.snapshot().active!!.generation == oldGeneration)
        check(voice.value)
        check(service.storedCapabilities(computer, newGeneration)!!.optBoolean("voice") == false)
        second.send("""{"v":2,"type":"control_result","requestId":"744d8cf0-af67-4896-a6fe-3a95232a2d78","result":"committed","controlEpoch":3,"active":true}""")
        idle()
        check(service.coordinator.snapshot().active!!.generation == newGeneration)
        check(!voice.value)
        check(service.storedCapabilities(computer, oldGeneration) == null)
        service.onMessage(JSONObject().put("type", "ready").put("computerId", computer)
            .put("connectionGeneration", oldGeneration).put("capabilities", oldCaps))
        check(!voice.value)
        check(service.storedCapabilities(computer, oldGeneration) == null)
        first.close()
        interim.close()
        second.close()
        phone.closeAll()
    }

    private class ControlledInput(private val readBlock: (ShortArray) -> Int) : PcmCaptureInput {
        override val initialized = true
        override var recording = false
        override val silenced = false
        override fun start() { recording = true }
        override fun read(samples: ShortArray) = readBlock(samples)
        override fun timestamp() = null
        override fun stop() { recording = false }
        override fun release() = Unit
    }

    private inner class Armed(val remoteIn: InputStream, val remoteOut: OutputStream, val sockets: List<Socket>, val server: ServerSocket) {
        private var hostSequence = 0
        fun send(json: String) {
            val fields = JSONObject(json)
                .put("session", "a".repeat(32))
                .put("seq", ++hostSequence)
            writeFrame(remoteOut, fields.toString())
        }

        fun close() {
            sockets.forEach { runCatching { it.close() } }
            runCatching { server.close() }
        }
    }

    private fun arm(phone: V2Phone, computerId: String, capabilities: JSONObject? = null): Armed {
        val opened = openReady(phone, computerId, capabilities)
        takeControl(phone, opened, computerId)
        return opened
    }

    private fun openReady(phone: V2Phone, computerId: String, capabilities: JSONObject? = null): Armed {
        val server = ServerSocket(0)
        val socket = Socket("127.0.0.1", server.localPort)
        val accepted = server.accept()
        accepted.soTimeout = 2_000
        val link = phone.open(socket.getInputStream(), socket.getOutputStream(), computerId)
        val remoteIn = accepted.getInputStream()
        val remoteOut = accepted.getOutputStream()
        check(readFrame(remoteIn).contains("\"type\":\"hello\""))
        val caps = capabilities ?: JSONObject()
        writeFrame(
            remoteOut,
            """{"v":2,"type":"ready","session":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","computerId":"$computerId","displayName":"Test host","controlEpoch":0,"active":false,"admission":"accepting","admissionVersion":1,"profile":{},"capabilities":$caps}""",
        )
        check(link.awaitReady(3_000))
        return Armed(remoteIn, remoteOut, listOf(socket, accepted), server)
    }

    private fun takeControl(phone: V2Phone, armed: Armed, computerId: String) {
        check(phone.linkFor(computerId)?.awaitReady(3_000) == true)
        check(phone.linkFor(computerId)?.requestFromSnapshot() != null)
        val request = readUntil(armed.remoteIn) { it.contains("\"type\":\"control_request\"") }
        val requestId = Regex("\"requestId\":\"([^\"]+)\"").find(request)!!.groupValues[1]
        armed.send("""{"v":2,"type":"control_commit","requestId":"$requestId","controlEpoch":3,"computerId":"$computerId","phoneId":"001122334455"}""")
        armed.send("""{"v":2,"type":"control_ready","requestId":"$requestId","controlEpoch":3}""")
        val deadline = System.currentTimeMillis() + 3_000
        while (phone.activeLink()?.session?.computerId != computerId && System.currentTimeMillis() < deadline) {
            Thread.sleep(20)
        }
        check(phone.isReady()) { "computer=$computerId active=${phone.activeLink()?.session?.computerId}" }
    }

    private fun idle() {
        Thread.sleep(50)
        shadowOf(Looper.getMainLooper()).idle()
    }

    private fun readUntil(input: InputStream, match: (String) -> Boolean): String {
        val frames = mutableListOf<String>()
        val deadline = System.currentTimeMillis() + 2_000
        while (System.currentTimeMillis() < deadline) {
            val frame = readFrame(input)
            frames += frame
            if (match(frame)) return frame
        }
        error(frames.toString())
    }

    private fun readAvailable(input: InputStream): List<String> {
        val frames = mutableListOf<String>()
        while (input.available() >= 4) frames += readFrame(input)
        return frames
    }

    private fun readFrame(input: InputStream): String {
        val lengthBytes = ByteArray(4)
        readFully(input, lengthBytes)
        val length = ByteBuffer.wrap(lengthBytes).int
        val body = ByteArray(length)
        readFully(input, body)
        return body.toString(Charsets.UTF_8)
    }

    private fun readFully(input: InputStream, bytes: ByteArray) {
        var offset = 0
        while (offset < bytes.size) {
            val count = input.read(bytes, offset, bytes.size - offset)
            if (count < 0) error("eof")
            offset += count
        }
    }

    private fun writeFrame(output: OutputStream, json: String) {
        val bytes = json.toByteArray(Charsets.UTF_8)
        output.write(ByteBuffer.allocate(4 + bytes.size).putInt(bytes.size).put(bytes).array())
        output.flush()
    }
}
