package com.clickpilot.mobile

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTimestamp
import android.media.MediaRecorder
import java.io.DataInputStream
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

internal const val REALTIME_QA_PACKAGE = "com.clickpilot.mobile.realtimeqa76"
internal const val FIXED_PCM_CUTOFF = "fixed_pcm_eof"
internal const val EMPTY_CAPTURE_CUTOFF = "not_started"

/** An injectable capture boundary; tests do not claim to exercise a real microphone. */
internal interface PcmCaptureInput {
    val initialized: Boolean
    val recording: Boolean
    val silenced: Boolean
    fun start()
    fun read(samples: ShortArray): Int
    fun timestamp(): CaptureTimestamp?
    fun stop()
    fun release()
}

internal fun microphoneInput(context: Context): PcmCaptureInput {
    if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
        throw SecurityException(context.getString(R.string.mic_revoked))
    }
    val minimum = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
    check(minimum > 0) { context.getString(R.string.mic_format) }
    val record = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, 16000,
        AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(minimum, 6400))
    return object : PcmCaptureInput {
        override val initialized get() = record.state == AudioRecord.STATE_INITIALIZED
        override val recording get() = record.recordingState == AudioRecord.RECORDSTATE_RECORDING
        override val silenced get() = android.os.Build.VERSION.SDK_INT >= 29 &&
            record.activeRecordingConfiguration?.isClientSilenced == true
        override fun start() = record.startRecording()
        override fun read(samples: ShortArray): Int =
            record.read(samples, 0, samples.size, AudioRecord.READ_NON_BLOCKING)
        override fun timestamp(): CaptureTimestamp? {
            val value = AudioTimestamp()
            return if (record.getTimestamp(value, AudioTimestamp.TIMEBASE_MONOTONIC) == AudioRecord.SUCCESS)
                CaptureTimestamp(value.framePosition, value.nanoTime) else null
        }
        override fun stop() = record.stop()
        override fun release() = record.release()
    }
}

/** Foreground-only owner. Normal finish drains the source cutoff; cancel drops it immediately. */
class PcmCapture internal constructor(
    private val context: Context,
    private val lease: CaptureLease = CaptureLease(),
    private val createInput: (Context) -> PcmCaptureInput = ::microphoneInput,
    private val nanoTime: () -> Long = System::nanoTime,
    private val pause: (Long) -> Unit = { Thread.sleep(it) },
) {
    private class Control(val stop: AtomicBoolean, val timing: FixedSourceTiming?) {
        val cutoff = CaptureCutoff()
    }
    private val current = AtomicReference<Control?>()

    fun isBusy(): Boolean = lease.isBusy()

    /** Compatibility for existing non-streaming consumers. */
    fun start(onStarted: () -> Unit, onFrame: (ByteArray) -> Boolean, onEnded: (String?) -> Unit): Boolean =
        start(onStarted, onFrame, { error, _ -> onEnded(error) }, preciseCutoff = false)

    internal fun start(
        onStarted: () -> Unit,
        onFrame: (ByteArray) -> Boolean,
        onEnded: (String?, VoiceEndSummary?) -> Unit,
        preciseCutoff: Boolean,
        fixedQaFile: File? = null,
        timing: FixedSourceTiming? = null,
        releasedAtNanos: Long? = null,
    ): Boolean {
        if (fixedQaFile != null && (!preciseCutoff || context.packageName != REALTIME_QA_PACKAGE)) return false
        val stop = lease.acquire() ?: return false
        val control = Control(stop, timing)
        current.set(control)
        releasedAtNanos?.let { requestFinish(control, it) }
        val thread = Thread({
            var record: PcmCaptureInput? = null
            var failure: String? = null
            var summary: VoiceEndSummary? = null
            val ledger = VoiceSampleLedger()
            var frameIndex = 0
            fun resolveCutoff(input: PcmCaptureInput): Long? {
                val timestamp = input.timestamp()
                val previous = control.cutoff.samples
                val boundary = control.cutoff.resolve(timestamp, ledger.totalSamples, nanoTime())
                if (previous == null && boundary != null && timestamp != null) {
                    timing?.mark('T', timestamp.frames.toInt(), boundary.toInt(), timestamp.monotonicNanos, nanoTime())
                }
                return boundary
            }
            try {
                if (fixedQaFile != null) {
                    summary = playFixedQa(fixedQaFile, control, ledger, onStarted, onFrame, timing)
                    return@Thread
                }
                if (stop.get()) return@Thread
                if (control.cutoff.requested()) {
                    summary = ledger.finish(0, EMPTY_CAPTURE_CUTOFF)
                    return@Thread
                }
                record = createInput(context)
                check(record.initialized) { context.getString(R.string.mic_init) }
                if (stop.get()) return@Thread
                if (control.cutoff.requested()) {
                    summary = ledger.finish(0, EMPTY_CAPTURE_CUTOFF)
                    return@Thread
                }
                record.start()
                check(stop.get() || record.recording) { context.getString(R.string.mic_start) }
                if (!stop.get()) timing?.mark('M', 0, 0, nanoTime())
                if (!stop.get() && !control.cutoff.requested()) onStarted()
                val samples = ShortArray(320) // 20 ms; preserve short final reads without padding.
                while (!stop.get()) {
                    if (control.cutoff.requested()) {
                        control.cutoff.checkDeadline(nanoTime())
                        if (!preciseCutoff) break
                        val boundary = resolveCutoff(record)
                        if (boundary == null) { pause(5); continue }
                        if (boundary == ledger.totalSamples) break
                    }
                    check(record.recording) { context.getString(R.string.mic_stopped) }
                    check(!record.silenced) { context.getString(R.string.mic_silenced) }
                    val readStarted = if (timing != null) nanoTime() else 0L
                    val count = record.read(samples)
                    val readCompleted = if (timing != null) nanoTime() else 0L
                    check(count in 0..samples.size) { context.getString(R.string.mic_read, count) }
                    if (stop.get()) break // Abort never submits the in-flight read.
                    if (preciseCutoff && control.cutoff.requested()) {
                        // Release may have raced the read. Retain it while resolving the source boundary.
                        while (!stop.get() && resolveCutoff(record) == null) {
                            pause(5)
                        }
                    }
                    if (stop.get()) break
                    val valid = control.cutoff.validSamples(count, ledger.totalSamples)
                    if (count > 0) timing?.mark('R', count, valid, readStarted, readCompleted)
                    if (valid > 0) {
                        val pcm = pcm16LittleEndian(samples, valid)
                        timing?.mark('P', frameIndex++, ledger.totalSamples.toInt(), readStarted, readCompleted)
                        ledger.append(pcm)
                        check(onFrame(pcm)) { context.getString(R.string.audio_unsent) }
                    }
                    if (control.cutoff.requested() &&
                        (!preciseCutoff || control.cutoff.samples == ledger.totalSamples)) break
                    if (count == 0) pause(5)
                }
                if (!stop.get() && control.cutoff.requested()) {
                    val cutoff = if (preciseCutoff) requireNotNull(control.cutoff.samples) else ledger.totalSamples
                    summary = ledger.finish(cutoff, if (preciseCutoff) "audio_timestamp" else "read_boundary")
                }
            } catch (e: SecurityException) {
                failure = context.getString(R.string.mic_revoked)
            } catch (e: Exception) {
                if (!stop.get()) failure = e.message ?: context.getString(R.string.mic_failed)
            } finally {
                val releaseStarted = if (timing != null && record != null) nanoTime() else 0L
                try { if (record?.recording == true) record.stop() }
                catch (_: Exception) { failure = failure ?: context.getString(R.string.mic_stop_failed) }
                var released = false
                try {
                    record?.release()
                    released = true
                } catch (_: Exception) {
                    failure = failure ?: context.getString(R.string.mic_release_failed)
                } finally {
                    if (releaseStarted != 0L) {
                        val releaseCompleted = nanoTime()
                        val result = summary.takeIf { released && failure == null && !stop.get() }
                        timing?.mark('U', if (released) 1 else 0, ledger.totalSamples.toInt(),
                            releaseStarted, releaseCompleted)
                        android.util.Log.i("ButtonPointRealtimeQA",
                            "mic_cleanup_start_ns=$releaseStarted release_ns=$releaseCompleted released=$released " +
                                "aborted=${stop.get()} valid_samples=${ledger.totalSamples} cutoff_method=${result?.cutoffMethod} " +
                                "source_sha256=${result?.pcmSha256}")
                    }
                    lease.finish(stop, released)
                    current.compareAndSet(control, null)
                }
                // No DATA send wait occurs while the microphone is owned. Only this callback may queue END.
                onEnded(failure, summary.takeIf { released && failure == null && !stop.get() })
            }
        }, "ButtonPoint-PCM")
        try { thread.start() } catch (_: Exception) {
            current.compareAndSet(control, null)
            lease.finish(stop, released = true)
            return false
        }
        return true
    }

    private fun playFixedQa(
        file: File, control: Control, ledger: VoiceSampleLedger,
        onStarted: () -> Unit, onFrame: (ByteArray) -> Boolean,
        timing: FixedSourceTiming?,
    ): VoiceEndSummary? {
        val size = file.length()
        require(size in 2..(VoiceSampleLedger.MAX_SAMPLES * 2) && size % 2 == 0L) { "qa_invalid_fixed_pcm" }
        val pcm = ByteArray(size.toInt())
        DataInputStream(file.inputStream()).use { input ->
            input.readFully(pcm)
            check(input.read() == -1) { "qa_fixed_pcm_changed" }
        }
        val origin = nanoTime()
        if (control.stop.get()) return null
        onStarted()
        var lateNotices = 0
        for (offset in pcm.indices step 640) {
            val due = origin + (offset / 2L) * 62_500
            while (!control.stop.get() && !control.cutoff.requested() && nanoTime() < due) pause(1)
            if (control.stop.get()) return null
            check(!control.cutoff.requested()) { "qa_fixed_pcm_released_before_eof" }
            val produced = nanoTime()
            val lateness = produced - due
            if (lateness >= 30_000_000L && lateNotices < 8) {
                lateNotices++
                android.util.Log.i("ButtonPointRealtimeQA",
                    "source_pacing offset=" + offset / 2 + " due_ns=$due late_ns=$lateness")
            }
            check(lateness < 100_000_000L) { "qa_fixed_pcm_pacing_late" }
            val frame = pcm.copyOfRange(offset, minOf(offset + 640, pcm.size))
            timing?.mark('P', offset / 640, offset / 2, due, produced)
            ledger.append(frame)
            check(onFrame(frame)) { context.getString(R.string.audio_unsent) }
        }
        check(!control.cutoff.requested()) { "qa_fixed_pcm_released_before_eof" }
        val summary = ledger.finish(size / 2, FIXED_PCM_CUTOFF)
        android.util.Log.i("ButtonPointRealtimeQA",
            "fixed_release_ns=" + nanoTime() + " cutoff= " + summary.sourceCutoffSamples +
                " frames=" + summary.frameCount + " sha256=" + summary.pcmSha256)
        return summary
    }

    /** Freeze release time only. The capture owner retains valid tail PCM and releases the mic. */
    fun finish(releasedAt: Long = nanoTime()): Boolean =
        current.get()?.let { requestFinish(it, releasedAt) } ?: false

    private fun requestFinish(control: Control, releasedAt: Long): Boolean {
        if (control.stop.get() || !control.cutoff.request(releasedAt)) return false
        control.timing?.mark('L', 0, 0, releasedAt)
        return true
    }

    /** Invalidates delivery immediately; bounded nonblocking reads observe this and release in finally. */
    fun cancel() {
        val timing = current.get()?.timing
        lease.cancel()
        timing?.mark('A', 0, 0, nanoTime())
    }
}
