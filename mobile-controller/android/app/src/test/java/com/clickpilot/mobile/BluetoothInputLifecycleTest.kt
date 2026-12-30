package com.clickpilot.mobile

import android.Manifest
import android.app.Application
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.os.Looper
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.Rule
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Robolectric
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import org.robolectric.shadows.ShadowBluetoothDevice
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.FileNotFoundException
import java.io.PipedInputStream
import java.io.PipedOutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

/** A test peer speaks the wire protocol over Robolectric's socket pipes, including delayed replies. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
@LooperMode(LooperMode.Mode.PAUSED)
class BluetoothInputLifecycleTest {
    @get:Rule val timingFiles = TemporaryFolder()
    private val session = "0123456789abcdef"
    private val incoming = mutableListOf<JSONObject>()
    private lateinit var client: BluetoothClient
    private lateinit var fromPhone: DataInputStream
    private lateinit var toPhone: DataOutputStream
    private var sequence = 0L

    @Before fun connect() = connectPeer(streaming = false)

    private fun connectPeer(streaming: Boolean, longAudio: Boolean = false, beforeDispatch: (String) -> Unit = {}) {
        val app: Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT)
        val device = requireNotNull(app.getSystemService(BluetoothManager::class.java))
            .adapter.getRemoteDevice("02:00:00:00:00:42")
        shadowOf(device).setBondState(BluetoothDevice.BOND_BONDED)
        val socket = shadowOf(device.createRfcommSocketToServiceRecord(BluetoothClient.SERVICE_UUID))
        // The default 1 KiB Robolectric pipe blocks a single full streaming frame.
        val output = if (longAudio) PipedInputStream(8192).also {
            socket.setOutputStream(PipedOutputStream(it))
        } else socket.outputStreamSink
        fromPhone = DataInputStream(output)
        toPhone = DataOutputStream(socket.inputStreamFeeder)
        client = BluetoothClient(object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: JSONObject) { incoming.add(message) }
        }, beforeDispatch)
        client.connect(device)
        assertEquals("hello", readFrame().getString("type"))
        reply("ready", fields = JSONObject().put("capabilities", JSONObject().put("voice_streaming_v2", streaming)))
        await("handshake") { client.isReady() }
        client.setInputEnabled(true)
    }

    @After fun disconnect() {
        if (::client.isInitialized) client.close()
        if (::toPhone.isInitialized) toPhone.close()
        if (::fromPhone.isInitialized) fromPhone.close()
    }

    @Test fun activeDragIsReleasedExactlyOnceOnFocusLoss() {
        assertTrue(client.drag(true))
        assertTrue(expect("drag").getBoolean("enabled"))
        client.setInputEnabled(false)
        client.setInputEnabled(false)
        assertFalse(expect("drag").getBoolean("enabled"))
        assertFalse(client.drag(true))
        resumeAndVerifyOneNewAction()
    }

    @Test fun pendingVoiceIsCancelledAndLateReadyDoesNotRestartRecording() {
        assertTrue(client.voiceStart("pending"))
        assertEquals("pending", expect("voice_start").getString("request"))
        client.setInputEnabled(false)
        assertEquals("pending", expect("voice_cancel").getString("request"))
        reply("voice_ready", "pending")
        reply("voice_error", "pending", "voice_cancelled")
        await("cancel reply") { incoming.any { it.optString("type") == "voice_error" } }
        assertFalse(incoming.any { it.optString("type") == "voice_ready" })
        assertNull(client.pendingVoiceRequest())
        assertFalse(client.voiceData("pending", byteArrayOf(0, 0)))
        resumeAndVerifyOneNewAction()
        assertFalse(client.voiceStart("pending"))
    }

    @Test fun recordingSendsCancelAndRejectsMorePcmOrEndAfterFocusLoss() {
        assertTrue(client.voiceStart("recording"))
        assertEquals("recording", expect("voice_start").getString("request"))
        reply("voice_ready", "recording")
        await("voice ready") { incoming.any { it.optString("type") == "voice_ready" } }
        assertTrue(client.voiceData("recording", byteArrayOf(1, 2)))
        val data = expect("voice_data")
        assertEquals("recording", data.getString("request"))
        assertEquals("AQI=", data.getString("pcm"))
        client.setInputEnabled(false)
        assertEquals("recording", expect("voice_cancel").getString("request"))
        assertFalse(client.voiceData("recording", byteArrayOf(3, 4)))
        assertFalse(client.voiceEnd("recording"))
        reply("voice_error", "recording", "voice_cancelled")
        await("recording released") { client.pendingVoiceRequest() == null }
        resumeAndVerifyOneNewAction()
        assertFalse(client.voiceData("recording", byteArrayOf(5, 6)))
    }

    @Test fun waitingReleaseDoesNotSendAudioFromAMicrophoneStartedAfterUp() {
        reconnectStreaming()
        val now = AtomicLong(1_000_000_000L)
        val reads = AtomicLong()
        val micStarted = AtomicLong()
        val released = AtomicLong()
        val capture = controlledCapture(now) {
            object : PcmCaptureInput {
                override val initialized = true
                override var recording = false
                override val silenced = false
                override fun start() { recording = true; micStarted.set(now.get()) }
                override fun read(samples: ShortArray): Int {
                    if (reads.incrementAndGet() != 1L) return 0
                    now.set(1_060_000_000L)
                    samples.fill(7)
                    return 320
                }
                override fun timestamp() = CaptureTimestamp(320, 1_060_000_000L)
                override fun stop() { recording = false }
                override fun release() { released.set(now.get()) }
            }
        }
        val activity = voiceActivity(capture)
        try {
            val request = beginActivityVoice(activity)
            activityRelease(activity, true, now.get())
            assertNull(callActivity(activity, "startVoice"))
            activityRelease(activity, false, 1_005_000_000L) // A second gesture cannot cancel normal finish.
            now.set(1_040_000_000L)
            readyActivityVoice(activity, request)
            awaitWithoutUi { !capture.isBusy() || reads.get() > 1 }
            val terminal = readFrame()
            println("WAITING UP ns=1000000000 mic_start_ns=${micStarted.get()} first_wire=${terminal.optString("type")} " +
                "samples=${terminal.optLong("sample_count")} mic_release_ns=${released.get()}")
            assertEquals("voice_end", terminal.getString("type"))
            assertEquals(0L, terminal.getLong("total_samples"))
            assertEquals(0L, micStarted.get())
            completeActivityVoice(activity, request)
        } finally {
            capture.cancel()
        }
    }

    @Test fun startingReleaseUsesUpEvenWhileAudioRecordStartHasNotReturned() {
        reconnectStreaming()
        val now = AtomicLong(1_000_000_000L)
        val starting = CountDownLatch(1)
        val allowStart = CountDownLatch(1)
        val released = AtomicLong()
        val capture = controlledCapture(now) {
            object : PcmCaptureInput {
                override val initialized = true
                override var recording = false
                override val silenced = false
                override fun start() {
                    starting.countDown()
                    check(allowStart.await(2, TimeUnit.SECONDS))
                    recording = true
                }
                override fun read(samples: ShortArray): Int = error("capture read after zero cutoff")
                override fun timestamp() = CaptureTimestamp(320, 1_060_000_000L)
                override fun stop() { recording = false }
                override fun release() { released.set(now.get()) }
            }
        }
        val activity = voiceActivity(capture)
        try {
            val request = beginActivityVoice(activity)
            readyActivityVoice(activity, request)
            assertTrue(starting.await(2, TimeUnit.SECONDS))
            now.set(1_020_000_000L)
            activityRelease(activity, true, now.get())
            assertNull(callActivity(activity, "startVoice"))
            now.set(1_060_000_000L)
            allowStart.countDown()
            val end = expect("voice_end")
            assertEquals(0L, end.getLong("source_cutoff_samples"))
            assertEquals(1_060_000_000L, released.get())
            println("STARTING UP ns=1020000000 source_start_ns=1040000000 cutoff=0 last_DATA=none " +
                "mic_release_ns=${released.get()} wire=voice_end")
            completeActivityVoice(activity, request)
        } finally {
            capture.cancel()
            allowStart.countDown()
        }
    }

    @Test fun recordingReleaseDuringTailSendsOnlySamplesThroughUpBeforeEnd() =
        runActivityTail(null)

    @Test fun normalSlideOutCancelsTheInFlightTail() =
        runActivityTail("slide")

    @Test fun lossOfInputOwnershipSupersedesNormalReleaseDuringTail() =
        runActivityTail("screen_off")

    private fun runActivityTail(cancelKind: String?) {
        val now = AtomicLong(1_000_000_000L)
        val dataTimes = java.util.Collections.synchronizedList(mutableListOf<Long>())
        reconnectStreaming { if (it == "voice_data") dataTimes.add(now.get()) }
        val tail = CountDownLatch(1)
        val allowTail = CountDownLatch(1)
        val released = AtomicLong()
        val capture = controlledCapture(now) {
            object : PcmCaptureInput {
                private var reads = 0
                override val initialized = true
                override var recording = false
                override val silenced = false
                override fun start() { recording = true }
                override fun read(samples: ShortArray): Int {
                    ++reads
                    if (reads == 1) {
                        now.set(1_020_000_000L)
                    } else {
                        tail.countDown()
                        check(allowTail.await(2, TimeUnit.SECONDS))
                    }
                    samples.fill(reads.toShort())
                    return 320
                }
                override fun timestamp() = CaptureTimestamp(640, 1_040_000_000L)
                override fun stop() { recording = false }
                override fun release() { released.set(now.get()) }
            }
        }
        val activity = voiceActivity(capture)
        try {
            val request = beginActivityVoice(activity)
            readyActivityVoice(activity, request)
            assertTrue(tail.await(2, TimeUnit.SECONDS))
            assertEquals(320, expect("voice_data").getInt("sample_count"))
            now.set(1_028_187_500L)
            activityRelease(activity, cancelKind != "slide", now.get())
            if (cancelKind == "screen_off") activity.onMessage(JSONObject().put("type", cancelKind))
            now.set(1_040_000_000L)
            allowTail.countDown()
            if (cancelKind == null) {
                val data = expect("voice_data")
                assertEquals(320L, data.getLong("sample_offset"))
                assertEquals(131, data.getInt("sample_count"))
                val end = expect("voice_end")
                assertEquals(451L, end.getLong("source_cutoff_samples"))
                assertEquals(451L, end.getLong("total_samples"))
                println("RECORDING UP ns=1028187500 source_start_ns=1000000000 cutoff=451 " +
                    "last_DATA_ns=${dataTimes.last()} last_DATA_samples=131 mic_release_ns=${released.get()} wire=voice_end")
            } else {
                expect("voice_cancel")
            }
            completeActivityVoice(activity, request, cancelled = cancelKind != null)
            awaitWithoutUi { released.get() != 0L }
            assertEquals(1_040_000_000L, released.get())
            if (cancelKind != null) {
                // Barrier verifies no in-flight DATA or END leaked after the cancellation.
                assertTrue(client.configGet())
                expect("config_get")
                assertEquals(1, dataTimes.size)
                println("$cancelKind UP ns=1028187500 source_start_ns=1000000000 " +
                    "last_DATA_ns=${dataTimes.last()} mic_release_ns=${released.get()} wire=voice_cancel")
            }
        } finally {
            capture.cancel()
            allowTail.countDown()
        }
    }

    @Test fun nearMinuteNormalReleaseCompletesWithoutLimitWarning() =
        runActivityLimit(readyDelayMs = 180, automatic = false)

    @Test fun holdingPastOneMinuteReportsAutomaticLimitAndEndsOnce() =
        runActivityLimit(readyDelayMs = 0, automatic = true)

    @Test fun delayedReadyReducesTheCaptureBudgetAndRetainsTheLastBatch() =
        runActivityLimit(readyDelayMs = 1320, automatic = true)

    private fun runActivityLimit(readyDelayMs: Long, automatic: Boolean) {
        reconnectStreaming(longAudio = true)
        val epoch = 1_000_000_000L
        val now = AtomicLong(epoch)
        val sourceStart = epoch + readyDelayMs * 1_000_000
        // The 250 ms poll need not align to the millisecond deadline.
        val releaseMs = if (automatic) 59_187L else 58_531L
        val expected = ((releaseMs - readyDelayMs) * 16).toInt()
        val permits = java.util.concurrent.Semaphore(0)
        val released = AtomicLong()
        val delivered = AtomicLong()
        val capture = controlledCapture(now) {
            object : PcmCaptureInput {
                override val initialized = true
                override var recording = false
                override val silenced = false
                override fun start() { recording = true }
                override fun read(samples: ShortArray): Int {
                    if (!permits.tryAcquire(5, TimeUnit.SECONDS)) return 0
                    val current = delivered.addAndGet(samples.size.toLong())
                    now.set(sourceStart + current * 62_500)
                    samples.fill(9)
                    return samples.size
                }
                override fun timestamp() =
                    CaptureTimestamp(delivered.get(), sourceStart + delivered.get() * 62_500)
                override fun stop() { recording = false }
                override fun release() { released.set(now.get()) }
            }
        }
        val activity = voiceActivity(capture)
        try {
            val request = beginActivityVoice(activity)
            val requestAt = MainActivity::class.java.getDeclaredField("requestedAt")
                .apply { isAccessible = true }.getLong(activity)
            now.set(sourceStart)
            readyActivityVoice(activity, request)
            val fullFrames = expected / 320
            repeat(fullFrames) {
                permits.release()
                val frame = expect("voice_data")
                assertEquals(it.toLong(), frame.getLong("frame_seq"))
                assertEquals(it * 320L, frame.getLong("sample_offset"))
                assertEquals(320, frame.getInt("sample_count"))
            }
            val release = epoch + releaseMs * 1_000_000
            now.set(epoch + (if (automatic) 58_937L else 58_500L) * 1_000_000)
            callActivity(activity, "updateVoiceTimer", requestAt + (now.get() - epoch) / 1_000_000, now.get())
            now.set(release)
            if (automatic) callActivity(activity, "updateVoiceTimer", requestAt + releaseMs, release)
            else activityRelease(activity, true, release)
            val statusAtRelease = callActivity(activity, "connectionNotice").toString()
            permits.release()
            val tail = expect("voice_data")
            assertEquals(expected % 320, tail.getInt("sample_count"))
            val end = expect("voice_end")
            assertEquals(expected, end.getInt("total_samples"))
            assertEquals(expected, end.getInt("source_cutoff_samples"))
            assertTrue("mic released before END read", released.get() >= release)
            val ledger = VoiceSampleLedger()
            val exact = byteArrayOf(9, 0)
            repeat(fullFrames) { ledger.append(ByteArray(640) { i -> exact[i % 2] }) }
            ledger.append(ByteArray(2 * (expected % 320)) { i -> exact[i % 2] })
            assertEquals(ledger.finish(expected.toLong(), "audio_timestamp").pcmSha256, end.getString("pcm_sha256"))
            completeActivityVoice(activity, request)
            val finalStatus = callActivity(activity, "connectionNotice").toString()
            if (automatic) activityRelease(activity, true, epoch + 61_000_000_000)
            val next = beginActivityVoice(activity)
            assertNotEquals(request, next)
            val application = RuntimeEnvironment.getApplication()
            println("request_ns=$epoch READY_ns=$sourceStart cutoff_ns=$release samples=$expected " +
                "last_DATA=${tail.getInt("sample_count")} mic_release_ns=${released.get()} END=true " +
                "during='$statusAtRelease' terminal='$finalStatus' late_up_ms=${if (automatic) 61000 else releaseMs} next=true")
            assertEquals(application.getString(if (automatic) R.string.voice_limit else R.string.voice_done), finalStatus)
            if (automatic) assertEquals(application.getString(R.string.voice_limit), statusAtRelease)
            assertNotEquals(application.getString(R.string.voice_limit), callActivity(activity, "connectionNotice"))
        } finally {
            capture.cancel()
            permits.release()
        }
    }

    private fun controlledCapture(now: AtomicLong, input: () -> PcmCaptureInput): PcmCapture =
        PcmCapture(RuntimeEnvironment.getApplication(), CaptureLease(AtomicReference<AtomicBoolean?>()),
            { input() }, now::get, { Thread.sleep(1) })

    private fun voiceActivity(capture: PcmCapture): MainActivity {
        val app: Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
        val activity = Robolectric.buildActivity(MainActivity::class.java).create().get()
        val type = MainActivity::class.java
        type.getDeclaredField("client").apply { isAccessible = true }.set(activity, client)
        type.getDeclaredField("capture\$delegate").apply { isAccessible = true }.set(activity, lazyOf(capture))
        type.getDeclaredField("foreground").apply { isAccessible = true }.setBoolean(activity, true)
        for (name in listOf("ready", "voiceCapable")) {
            val field = type.getDeclaredField("$name\$delegate").apply { isAccessible = true }
            @Suppress("UNCHECKED_CAST")
            (field.get(activity) as androidx.compose.runtime.MutableState<Boolean>).value = true
        }
        return activity
    }

    private fun callActivity(activity: MainActivity, name: String, vararg arguments: Any): Any? =
        MainActivity::class.java.declaredMethods.single { it.name == name && it.parameterCount == arguments.size }
            .apply { isAccessible = true }.invoke(activity, *arguments)

    private fun activityRelease(activity: MainActivity, normal: Boolean, at: Long) {
        callActivity(activity, "finishVoice", normal, at)
    }

    private fun beginActivityVoice(activity: MainActivity): String =
        (callActivity(activity, "startVoice") as String).also {
            assertEquals(it, expect("voice_start").getString("request"))
        }

    private fun readyActivityVoice(activity: MainActivity, request: String) {
        reply("voice_ready", request, fields = JSONObject().put("mode", "streaming_v2"))
        await("activity voice ready") { incoming.any { it.optString("type") == "voice_ready" } }
        activity.onMessage(incoming.last { it.optString("type") == "voice_ready" })
    }

    private fun completeActivityVoice(activity: MainActivity, request: String, cancelled: Boolean = false) {
        reply("voice_done", request, fields = JSONObject().put("cancelled", cancelled))
        await("activity voice terminal") { incoming.any { it.optString("type") == "voice_done" } }
        activity.onMessage(incoming.last { it.optString("type") == "voice_done" })
        assertNull(client.pendingVoiceRequest())
    }

    @Test fun legacyVoiceRejectionPromptsCheckingOriginalFieldWithoutOpeningMicrophone() {
        val capture = controlledCapture(AtomicLong(0)) { error("The rejected request must not open the microphone") }
        val activity = voiceActivity(capture)
        val request = beginActivityVoice(activity)
        reply("voice_error", request, code = "voice_barrier_unconfirmed")
        await("activity voice rejection") { incoming.any { it.optString("type") == "voice_error" } }
        activity.onMessage(incoming.last { it.optString("type") == "voice_error" })
        assertNull(client.pendingVoiceRequest())
        assertFalse(capture.isBusy())
        assertEquals(activity.getString(R.string.voice_previous_unconfirmed), callActivity(activity, "connectionNotice"))
    }

    private fun awaitWithoutUi(condition: () -> Boolean) {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(3)
        while (!condition()) {
            assertTrue("timed out without dispatching the UI queue", System.nanoTime() < until)
            Thread.sleep(1)
        }
    }

    @Test fun holdingAnOldStickAcrossResumeCannotMoveTheCursorAgain() {
        val finger = requireNotNull(client.beginStickMotion())
        repeat(4) {
            client.stickMove(finger, 2, -3)
            val step = expect("move")
            assertEquals(2, step.getInt("dx"))
            assertEquals(-3, step.getInt("dy"))
        }
        client.setInputEnabled(false)
        repeat(4) { client.stickMove(finger, 10, 10) }
        assertNull(client.beginStickMotion())
        resumeAndVerifyOneNewAction { repeat(4) { client.stickMove(finger, 10, 10) } }
    }

    @Test fun fixedQaRequiresStreamingAndKeepsItsOwnCutoffMethod() {
        assertFalse(client.voiceStart("legacy-fixture", fixedQaSource = true))
        reconnectStreaming()
        assertTrue(client.voiceStart("fixed-fixture", fixedQaSource = true))
        assertEquals("streaming_v2", expect("voice_start").getString("mode"))
        reply("voice_ready", "fixed-fixture", fields = JSONObject().put("mode", "streaming_v2"))
        await("fixture ready") { incoming.any { it.optString("type") == "voice_ready" } }
        val pcm = byteArrayOf(1, 2)
        assertTrue(client.voiceData("fixed-fixture", pcm))
        assertEquals(1, expect("voice_data").getInt("sample_count"))
        val source = VoiceSampleLedger().apply { append(pcm) }.finish(1, FIXED_PCM_CUTOFF)
        assertTrue(client.voiceEnd("fixed-fixture", source))
        assertEquals(source.pcmSha256, expect("voice_end").getString("pcm_sha256"))
    }

    @Test fun streamingSendsDataBeforeEndAndCarriesIndependentSourceSummary() {
        reconnectStreaming()
        startStreaming("stream")
        val source = VoiceSampleLedger()
        val first = byteArrayOf(1, 2, 3, 4)
        source.append(first)
        assertTrue(client.voiceData("stream", first))
        first[0] = 99
        val data = expect("voice_data") // A real entry reaches the wire while the source is still active.
        assertEquals(0L, data.getLong("frame_seq"))
        assertEquals(0L, data.getLong("sample_offset"))
        assertEquals(2, data.getInt("sample_count"))
        assertEquals("AQIDBA==", data.getString("pcm"))
        val tail = byteArrayOf(5, 6)
        source.append(tail)
        assertTrue(client.voiceData("stream", tail))
        val summary = source.finish(3, "audio_timestamp")
        assertTrue(client.voiceEnd("stream", summary))
        assertFalse(client.voiceData("stream", byteArrayOf(7, 8)))
        val last = expect("voice_data")
        assertEquals(1L, last.getLong("frame_seq"))
        assertEquals(2L, last.getLong("sample_offset"))
        assertEquals(1, last.getInt("sample_count"))
        val end = expect("voice_end")
        assertEquals(2L, end.getLong("frame_count"))
        assertEquals(3L, end.getLong("total_samples"))
        assertEquals(3L, end.getLong("source_cutoff_samples"))
        assertEquals(summary.pcmSha256, end.getString("pcm_sha256"))
        reply("voice_done", "stream", fields = JSONObject().put("cancelled", false))
        await("stream released") { client.pendingVoiceRequest() == null }
    }

    @Test fun wrongSourceDigestCancelsInsteadOfSendingEndForReceivedSubset() {
        reconnectStreaming()
        startStreaming("missing-tail")
        assertTrue(client.voiceData("missing-tail", byteArrayOf(1, 2)))
        expect("voice_data")
        val source = VoiceSampleLedger().apply { append(byteArrayOf(1, 2, 3, 4)) }.finish(2, "audio_timestamp")
        assertFalse(client.voiceEnd("missing-tail", source))
        assertEquals("missing-tail", expect("voice_cancel").getString("request"))
        assertFalse(client.voiceData("missing-tail", byteArrayOf(3, 4)))
    }

    @Test fun cancelAfterEndCannotBeOverwrittenByDelayedNormalSuccess() {
        reconnectStreaming()
        startStreaming("finishing")
        val pcm = byteArrayOf(1, 2)
        val source = VoiceSampleLedger().apply { append(pcm) }.finish(1, "audio_timestamp")
        assertTrue(client.voiceData("finishing", pcm))
        assertTrue(client.voiceEnd("finishing", source))
        expect("voice_data")
        expect("voice_end")
        assertTrue(client.voiceCancel("finishing"))
        expect("voice_cancel")
        reply("voice_done", "finishing", fields = JSONObject().put("cancelled", false))
        reply("pong")
        await("late success processed") { incoming.any { it.optString("type") == "pong" } }
        assertEquals("finishing", client.pendingVoiceRequest())
        assertFalse(incoming.any { it.optString("type") == "voice_done" })
        reply("voice_done", "finishing", fields = JSONObject().put("cancelled", true))
        await("cancel acknowledged") { client.pendingVoiceRequest() == null }
    }

    @Test fun matchedCancelExportsFixedTimingWithoutActivityHandlingReply() {
        reconnectStreaming()
        val directory = timingFiles.newFolder()
        val timing = FixedSourceTiming(directory)
        assertTrue(client.voiceStart("fixed", fixedQaSource = true, timing = timing))
        expect("voice_start")
        reply("voice_ready", "fixed", fields = JSONObject().put("mode", "streaming_v2"))
        await("fixed ready") { incoming.any { it.optString("type") == "voice_ready" } }
        assertTrue(client.voiceData("fixed", byteArrayOf(1, 2)))
        expect("voice_data")
        client.setInputEnabled(false)
        expect("voice_cancel")
        reply("voice_done", "fixed", fields = JSONObject().put("cancelled", false))
        reply("pong")
        await("late success processed") { incoming.any { it.optString("type") == "pong" } }
        assertEquals("fixed", client.pendingVoiceRequest())
        assertTrue(directory.listFiles().orEmpty().isEmpty())

        reply("voice_done", "fixed", fields = JSONObject().put("cancelled", true))
        var trace: List<String>? = null
        await("published timing trace is readable") {
            val reports = directory.listFiles().orEmpty().filter { it.extension == "tsv" }
            if (reports.isEmpty()) return@await false
            try {
                trace = reports.single().readLines()
                true
            } catch (_: FileNotFoundException) {
                // Allow a transient open failure within the existing export deadline.
                false
            }
        }
        assertNull(client.pendingVoiceRequest())
        val exportedRows = requireNotNull(trace)
        assertTrue(exportedRows.any { it.startsWith("Q\t0\t0\t") })
        assertEquals("# cancelled", exportedRows.last())
    }

    @Test fun negotiatedModeMustBeEchoedBeforeAnyMicrophoneStart() {
        reconnectStreaming()
        assertTrue(client.voiceStart("no-echo"))
        assertEquals("streaming_v2", expect("voice_start").getString("mode"))
        reply("voice_ready", "no-echo")
        await("mode rejection") { !client.isReady() }
        assertFalse(incoming.any { it.optString("type") == "voice_ready" })
    }

    @Test fun cancelDiscardsAnEndAlreadyResolvedByWriterWithoutASequenceGap() {
        val resolvedEnd = CountDownLatch(1)
        val releaseWriter = CountDownLatch(1)
        reconnectStreaming { type ->
            if (type == "voice_end") {
                resolvedEnd.countDown()
                check(releaseWriter.await(2, TimeUnit.SECONDS))
            }
        }
        startStreaming("resolved-end")
        val pcm = byteArrayOf(1, 2)
        assertTrue(client.voiceData("resolved-end", pcm))
        expect("voice_data")
        val source = VoiceSampleLedger().apply { append(pcm) }.finish(1, "audio_timestamp")
        assertTrue(client.voiceEnd("resolved-end", source))
        assertTrue(resolvedEnd.await(2, TimeUnit.SECONDS))
        assertTrue(client.voiceCancel("resolved-end"))
        releaseWriter.countDown()
        // expect() also proves connection seq stayed gap-free when END was discarded.
        assertEquals("resolved-end", expect("voice_cancel").getString("request"))
        reply("voice_done", "resolved-end", fields = JSONObject().put("cancelled", false))
        reply("pong")
        await("normal done ignored") { incoming.any { it.optString("type") == "pong" } }
        assertEquals("resolved-end", client.pendingVoiceRequest())
        reply("voice_done", "resolved-end", fields = JSONObject().put("cancelled", true))
        await("cancel done") { client.pendingVoiceRequest() == null }
    }

    @Test fun legacyHostRemainsUsableWithoutClaimingStreaming() {
        assertTrue(client.voiceStart("legacy"))
        assertFalse(expect("voice_start").has("mode"))
        reply("voice_ready", "legacy")
        await("legacy ready") { incoming.any { it.optString("type") == "voice_ready" } }
        assertFalse(client.isStreamingVoice("legacy"))
        assertTrue(client.voiceData("legacy", byteArrayOf(1, 2)))
        assertFalse(expect("voice_data").has("sample_offset"))
        assertTrue(client.voiceEnd("legacy"))
        assertFalse(expect("voice_end").has("source_cutoff_samples"))
    }

    private fun reconnectStreaming(longAudio: Boolean = false, beforeDispatch: (String) -> Unit = {}) {
        disconnect()
        // Robolectric 4.14 caches one socket per process; use a fresh pipe after closing it.
        ShadowBluetoothDevice.reset()
        incoming.clear()
        sequence = 0L
        connectPeer(streaming = true, longAudio = longAudio, beforeDispatch = beforeDispatch)
    }

    private fun startStreaming(request: String) {
        assertTrue(client.voiceStart(request))
        assertEquals("streaming_v2", expect("voice_start").getString("mode"))
        reply("voice_ready", request, fields = JSONObject().put("mode", "streaming_v2"))
        await("streaming ready") { incoming.any { it.optString("type") == "voice_ready" } }
        assertTrue(client.isStreamingVoice(request))
    }

    @Test fun anOldTouchCannotResumeWithTheSameAuthorizedConnection() {
        val touch = requireNotNull(client.beginTouchpadGesture())
        client.setInputEnabled(false)
        resumeAndVerifyOneNewAction {
            assertFalse(client.move(9, 9, touch))
            assertFalse(client.scroll(1, 1, touch))
        }
    }

    private fun resumeAndVerifyOneNewAction(afterResume: () -> Unit = {}) {
        assertFalse(client.sendAction("keyboard.enter"))
        assertNull(client.beginTouchpadGesture())
        assertFalse(client.move(9, 9, -1))
        assertFalse(client.scroll(1, 1, -1))
        assertFalse(client.voiceStart("background"))
        assertTrue(client.configGet())
        expect("config_get") // Drain every earlier wire frame, including unexpected input.
        client.setInputEnabled(true)
        afterResume()
        assertTrue(client.sendAction("keyboard.enter"))
        assertTrue(client.configGet())
        assertEquals("keyboard.enter", expect("action").getString("id"))
        expect("config_get")
        assertTrue(client.isReady())
    }

    private fun expect(type: String): JSONObject {
        while (true) {
            val frame = readFrame()
            assertEquals(session, frame.getString("session"))
            assertEquals(++sequence, frame.getLong("seq"))
            if (frame.getString("type") == "ping") reply("pong")
            else {
                assertEquals(type, frame.getString("type"))
                return frame
            }
        }
    }

    private fun readFrame(): JSONObject {
        await("frame header") { fromPhone.available() >= 4 }
        val length = fromPhone.readInt()
        assertTrue("frame size: $length", length in 1..8192)
        val payload = ByteArray(length)
        var offset = 0
        while (offset < length) {
            await("frame payload") { fromPhone.available() > 0 }
            val count = fromPhone.read(payload, offset, minOf(length - offset, fromPhone.available()))
            assertTrue("frame payload ended early", count > 0)
            offset += count
        }
        return JSONObject(payload.toString(Charsets.UTF_8))
    }

    private fun reply(type: String, request: String? = null, code: String? = null, fields: JSONObject? = null) {
        val frame = JSONObject().put("v", 1).put("type", type).put("session", session)
        if (fields != null) fields.keys().forEach { frame.put(it, fields.get(it)) }
        if (request != null) frame.put("request", request)
        if (code != null) frame.put("code", code)
        val payload = frame.toString().toByteArray(Charsets.UTF_8)
        toPhone.writeInt(payload.size)
        toPhone.write(payload)
        toPhone.flush()
    }

    private fun await(description: String, condition: () -> Boolean) {
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
        while (!condition()) {
            shadowOf(Looper.getMainLooper()).idle()
            assertTrue("Timed out waiting for $description", System.nanoTime() < deadline)
            Thread.sleep(2)
        }
    }
}
