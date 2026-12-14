package com.clickpilot.mobile

import android.Manifest
import android.app.Application
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

/** Capture-owner integration with a deterministic input; no microphone or Bluetooth claim. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PcmCaptureTest {
    private val app: Application = RuntimeEnvironment.getApplication()

    private class Input(val readBlock: (ShortArray) -> Int) : PcmCaptureInput {
        override val initialized = true
        override var recording = false
        override val silenced = false
        var stamp: CaptureTimestamp? = CaptureTimestamp(451, 1_000_000_000L)
        @Volatile var released = false
        var releaseFails = false
        var failStart = false
        var failStartSecurity = false
        var starts = 0
        override fun start() {
            if (failStartSecurity) throw SecurityException("revoked-at-start")
            if (failStart) error("mic_start_failed")
            starts += 1
            recording = true
        }
        override fun read(samples: ShortArray) = readBlock(samples)
        override fun timestamp() = stamp
        override fun stop() { recording = false }
        override fun release() { if (releaseFails) error("release_failed"); released = true }
    }

    private class Result {
        val frames = mutableListOf<ByteArray>()
        val ended = CountDownLatch(1)
        var error: String? = null
        var summary: VoiceEndSummary? = null
        var releasedBeforeEnd = false
        fun await() { assertTrue("capture owner did not finish", ended.await(3, TimeUnit.SECONDS)) }
    }

    private fun start(capture: PcmCapture, input: Input, precise: Boolean, rejectFrame: Boolean = false): Result {
        val result = Result()
        assertTrue(capture.start({}, { pcm -> result.frames.add(pcm); !rejectFrame }, { error, summary ->
            result.error = error
            result.summary = summary
            result.releasedBeforeEnd = input.released
            result.ended.countDown()
        }, precise))
        return result
    }

    @Test fun fixedQaRecordsItsOwnEofAndNeverOpensAudioRecord() {
        val qa = object : android.content.ContextWrapper(app) {
            override fun getPackageName() = REALTIME_QA_PACKAGE
        }
        val now = AtomicLong()
        val capture = PcmCapture(qa, CaptureLease(AtomicReference<AtomicBoolean?>()),
            { error("microphone must not open") }, { now.get() }, { now.addAndGet(it * 1_000_000) })
        val data = ByteArray(642) { (it % 97).toByte() }
        val file = java.io.File.createTempFile("voice-fixture", ".pcm", app.cacheDir)
        try {
            file.writeBytes(data)
            val result = Result()
            assertTrue(capture.start({}, { result.frames.add(it) }, { error, summary ->
                result.error = error
                result.summary = summary
                result.releasedBeforeEnd = !capture.isBusy()
                result.ended.countDown()
            }, true, file))
            result.await()
            assertNull(result.error)
            assertTrue(result.releasedBeforeEnd)
            assertEquals(listOf(640, 2), result.frames.map { it.size })
            assertArrayEquals(data, result.frames[0] + result.frames[1])
            assertEquals(FIXED_PCM_CUTOFF, result.summary?.cutoffMethod)
            assertEquals(321L, result.summary?.sourceCutoffSamples)
            val regular = PcmCapture(object : android.content.ContextWrapper(app) {
                override fun getPackageName() = "com.clickpilot.mobile.debug"
            })
            assertFalse(regular.start({}, { true }, { _, _ -> }, true, file))
        } finally { file.delete() }
    }

    @Test fun releaseBetweenReadAndDeliveryRetainsExactTailThenReleasesBeforeEnd() {
        val readingTail = CountDownLatch(1)
        val finishRead = CountDownLatch(1)
        var reads = 0
        val input = Input { buffer ->
            reads += 1
            if (reads == 2) {
                readingTail.countDown()
                check(finishRead.await(2, TimeUnit.SECONDS))
            }
            buffer.fill(reads.toShort())
            320
        }
        val capture = PcmCapture(app, CaptureLease(AtomicReference<AtomicBoolean?>()), { input }, { 1_000_000_000L })
        val result = start(capture, input, true)
        assertTrue(readingTail.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        finishRead.countDown()
        result.await()
        assertNull(result.error)
        assertEquals(listOf(640, 262), result.frames.map { it.size })
        assertEquals(451L, result.summary?.totalSamples)
        assertEquals(451L, result.summary?.sourceCutoffSamples)
        assertEquals(2L, result.summary?.frameCount)
        assertTrue(result.releasedBeforeEnd)
        assertFalse(capture.isBusy())
        val received = VoiceSampleLedger().apply { result.frames.forEach { append(it) } }.finish()
        assertTrue(requireNotNull(result.summary).agreesWith(received))
    }

    @Test fun cancelSupersedesFinishAndDropsTheInFlightTail() {
        val reading = CountDownLatch(1)
        val releaseRead = CountDownLatch(1)
        val input = Input { buffer ->
            reading.countDown()
            check(releaseRead.await(2, TimeUnit.SECONDS))
            buffer.fill(1)
            131
        }
        val capture = PcmCapture(app, CaptureLease(AtomicReference<AtomicBoolean?>()), { input }, { 1_000_000_000L })
        val result = start(capture, input, true)
        assertTrue(reading.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        capture.cancel()
        releaseRead.countDown()
        result.await()
        assertTrue(result.frames.isEmpty())
        assertNull(result.summary)
        assertTrue(result.releasedBeforeEnd)
        assertFalse(capture.isBusy())
    }

    @Test fun legacyFinishRetainsAnInFlightShortReadWithoutRequiringTimestamps() {
        val reading = CountDownLatch(1)
        val releaseRead = CountDownLatch(1)
        val input = Input { buffer ->
            reading.countDown()
            check(releaseRead.await(2, TimeUnit.SECONDS))
            buffer.fill(1)
            131
        }.apply { stamp = null }
        val capture = PcmCapture(app, CaptureLease(AtomicReference<AtomicBoolean?>()), { input })
        val result = start(capture, input, false)
        assertTrue(reading.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        releaseRead.countDown()
        result.await()
        assertNull(result.error)
        assertEquals(listOf(262), result.frames.map { it.size })
        assertEquals("read_boundary", result.summary?.cutoffMethod)
        assertTrue(result.releasedBeforeEnd)
    }

    @Test fun unavailableStrictTimestampFailsAndStillReleasesTheMicrophone() {
        val reading = CountDownLatch(1)
        val releaseRead = CountDownLatch(1)
        val now = AtomicLong(1_000_000_000L)
        val input = Input {
            reading.countDown()
            check(releaseRead.await(2, TimeUnit.SECONDS))
            0
        }.apply { stamp = null }
        val capture = PcmCapture(app, CaptureLease(AtomicReference<AtomicBoolean?>()), { input }, now::get,
            { now.addAndGet(100_000_000L) })
        val result = start(capture, input, true)
        assertTrue(reading.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        releaseRead.countDown()
        result.await()
        assertEquals("voice_capture_drain_timeout", result.error)
        assertNull(result.summary)
        assertTrue(result.releasedBeforeEnd)
    }

    @Test fun failedQueueAdmissionReleasesMicWithoutAnyEndSummary() {
        val input = Input { buffer -> buffer.fill(1); 131 }
        val capture = PcmCapture(app, CaptureLease(AtomicReference<AtomicBoolean?>()), { input })
        val result = start(capture, input, true, rejectFrame = true)
        result.await()
        assertNotNull(result.error)
        assertNull(result.summary)
        assertTrue(result.releasedBeforeEnd)
    }

    @Test fun failedMicrophoneReleaseRetainsCleanupDebt() {
        val slot = AtomicReference<AtomicBoolean?>()
        val reading = CountDownLatch(1)
        val input = Input { reading.countDown(); 0 }.apply { releaseFails = true }
        val capture = PcmCapture(app, CaptureLease(slot), { input })
        val result = start(capture, input, false)
        assertTrue(reading.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        result.await()
        assertNotNull(result.error)
        assertNull(result.summary)
        assertTrue(capture.isBusy())
    }

    @Test fun microphoneInputFailsClosedUntilRecordPermissionIsGranted() {
        try {
            microphoneInput(app)
            fail("missing permission must not construct a recorder")
        } catch (error: SecurityException) {
            assertEquals(app.getString(R.string.mic_revoked), error.message)
        }
        val shadow = shadowOf(app)
        shadow.grantPermissions(Manifest.permission.RECORD_AUDIO)
        shadow.denyPermissions(Manifest.permission.RECORD_AUDIO)
        try {
            microphoneInput(app)
            fail("revoked permission must not construct a recorder")
        } catch (error: SecurityException) {
            assertEquals(app.getString(R.string.mic_revoked), error.message)
        }
        shadow.grantPermissions(Manifest.permission.RECORD_AUDIO)
        val opened = microphoneInput(app)
        try {
            assertTrue(opened.initialized)
        } finally {
            opened.release()
        }
    }

    @Test fun permissionFailureBeforeCaptureCanStartAgain() {
        var permit = false
        val input = Input { 0 }
        val capture = PcmCapture(app, CaptureLease(AtomicReference()), {
            if (!permit) throw SecurityException(app.getString(R.string.mic_revoked))
            input
        })
        val denied = Result()
        assertTrue(capture.start({}, { true }, { error, summary ->
            denied.error = error
            denied.summary = summary
            denied.ended.countDown()
        }, false))
        denied.await()
        assertEquals(app.getString(R.string.mic_revoked), denied.error)
        assertNull(denied.summary)
        assertFalse(capture.isBusy())

        permit = true
        val result = start(capture, input, false)
        assertTrue(capture.finish())
        result.await()
        assertNull(result.error)
        assertFalse(capture.isBusy())
    }

    @Test fun startFailureReleasesTheCaptureAndAllowsAnotherRecording() {
        val failed = Input { 0 }.apply { failStart = true }
        val healthy = Input { 320 }
        var which = failed
        val capture = PcmCapture(app, CaptureLease(AtomicReference()), { _ -> which })
        val first = Result()
        assertTrue(capture.start({}, { true }, { error, summary ->
            first.error = error
            first.summary = summary
            first.ended.countDown()
        }, false))
        first.await()
        assertNotNull(first.error)
        assertNull(first.summary)
        assertTrue(failed.released)
        assertFalse(capture.isBusy())
        which = healthy
        val started = CountDownLatch(1)
        val frame = CountDownLatch(1)
        val second = Result()
        assertTrue(capture.start({ started.countDown() }, { pcm ->
            second.frames.add(pcm)
            frame.countDown()
            true
        }, { error, summary ->
            second.error = error
            second.summary = summary
            second.releasedBeforeEnd = healthy.released
            second.ended.countDown()
        }, false))
        assertTrue(started.await(2, TimeUnit.SECONDS))
        assertTrue(frame.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        second.await()
        assertNull(second.error)
        assertNotEquals(EMPTY_CAPTURE_CUTOFF, second.summary?.cutoffMethod)
        assertTrue(second.frames.isNotEmpty())
        assertTrue(second.releasedBeforeEnd)
        assertEquals(1, healthy.starts)
        assertFalse(capture.isBusy())
    }

    @Test fun controlledCaptureStartsTwiceAndKeepsOneFrame() {
        val created = mutableListOf<Input>()
        val capture = PcmCapture(app, CaptureLease(AtomicReference()), {
            Input { 320 }.also { created += it }
        })
        val first = finishAfterFrame(capture)
        val second = finishAfterFrame(capture)
        assertEquals(2, created.size)
        assertEquals(listOf(1, 1), created.map { it.starts })
        assertTrue(created.all { it.released })
        assertNotEquals(EMPTY_CAPTURE_CUTOFF, first.summary?.cutoffMethod)
        assertNotEquals(EMPTY_CAPTURE_CUTOFF, second.summary?.cutoffMethod)
    }

    @Test fun robolectricAudioRecordStartIsNotDeviceAcceptance() {
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
        val opened = microphoneInput(app)
        try {
            assertTrue(opened.initialized)
        } finally {
            opened.release()
        }
        val capture = PcmCapture(app, CaptureLease(AtomicReference()))
        val result = Result()
        assertTrue(capture.start({}, { true }, { error, summary ->
            result.error = error
            result.summary = summary
            result.ended.countDown()
        }, false))
        result.await()
        if (result.error != null) {
            assertNull(result.summary)
        } else {
            assertNotEquals(EMPTY_CAPTURE_CUTOFF, result.summary?.cutoffMethod)
        }
        assertFalse(capture.isBusy())
    }

    @Test fun permissionCanPassAndThenFailAtCreateOrStart() {
        val input = Input { 320 }
        val gate = java.util.concurrent.atomic.AtomicReference("create")
        val capture = PcmCapture(app, CaptureLease(AtomicReference()), {
            if (gate.get() == "create") throw SecurityException("gate=" + gate.get())
            input
        })
        val created = Result()
        assertTrue(capture.start({}, { true }, { error, summary ->
            created.error = error
            created.summary = summary
            created.ended.countDown()
        }, false))
        created.await()
        assertEquals(app.getString(R.string.mic_revoked), created.error)
        assertNull(created.summary)
        assertFalse(capture.isBusy())

        gate.set("start")
        input.failStart = true
        val started = Result()
        assertTrue(capture.start({}, { true }, { error, summary ->
            started.error = error
            started.summary = summary
            started.ended.countDown()
        }, false))
        started.await()
        assertEquals("mic_start_failed", started.error)
        assertNull(started.summary)
        assertTrue(input.released)
        assertFalse(capture.isBusy())

        gate.set("run")
        input.failStart = false
        input.released = false
        val frame = CountDownLatch(1)
        val recovered = Result()
        val began = CountDownLatch(1)
        assertTrue(capture.start({ began.countDown() }, { pcm ->
            recovered.frames.add(pcm)
            frame.countDown()
            true
        }, { error, summary ->
            recovered.error = error
            recovered.summary = summary
            recovered.releasedBeforeEnd = input.released
            recovered.ended.countDown()
        }, false))
        assertTrue(began.await(2, TimeUnit.SECONDS))
        assertTrue(frame.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        recovered.await()
        assertNull(recovered.error)
        assertNotEquals(EMPTY_CAPTURE_CUTOFF, recovered.summary?.cutoffMethod)
        assertTrue(recovered.releasedBeforeEnd)
        assertFalse(capture.isBusy())
    }

    @Test fun startSecurityExceptionUsesThePermissionMessageAndCanRecordAgain() {
        val input = Input { 320 }
        input.failStartSecurity = true
        val capture = PcmCapture(app, CaptureLease(AtomicReference()), { input })
        val failed = Result()
        assertTrue(capture.start({}, { true }, { error, summary ->
            failed.error = error
            failed.summary = summary
            failed.ended.countDown()
        }, false))
        failed.await()
        assertEquals(app.getString(R.string.mic_revoked), failed.error)
        assertNull(failed.summary)
        assertTrue(input.released)
        assertFalse(capture.isBusy())
        input.failStartSecurity = false
        input.released = false
        val recovered = finishAfterFrame(capture)
        assertEquals(1, input.starts)
        assertNotEquals(EMPTY_CAPTURE_CUTOFF, recovered.summary?.cutoffMethod)
        assertTrue(input.released)
    }

    private fun finishAfterFrame(capture: PcmCapture): Result {
        val started = CountDownLatch(1)
        val frame = CountDownLatch(1)
        val result = Result()
        assertTrue(capture.start({ started.countDown() }, { pcm ->
            result.frames.add(pcm)
            frame.countDown()
            true
        }, { error, summary ->
            result.error = error
            result.summary = summary
            result.ended.countDown()
        }, false))
        assertTrue(started.await(2, TimeUnit.SECONDS))
        assertTrue("error=${result.error} frames=${result.frames.size}", frame.await(2, TimeUnit.SECONDS))
        assertTrue(capture.finish())
        result.await()
        assertNull(result.error)
        assertNotEquals(EMPTY_CAPTURE_CUTOFF, result.summary?.cutoffMethod)
        assertTrue(result.frames.isNotEmpty())
        return result
    }
}
