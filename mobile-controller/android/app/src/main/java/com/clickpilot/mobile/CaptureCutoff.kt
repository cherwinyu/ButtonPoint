package com.clickpilot.mobile

import java.util.concurrent.atomic.AtomicReference

internal data class CaptureTimestamp(val frames: Long, val monotonicNanos: Long)

/** One immutable release boundary. Only the capture owner resolves it to source samples. */
internal class CaptureCutoff {
    companion object {
        const val DRAIN_TIMEOUT_NANOS = 250_000_000L
        private const val MAX_TIMESTAMP_DISTANCE_NANOS = 1_000_000_000L
    }

    private val releasedAt = AtomicReference<Long?>()
    var samples: Long? = null
        private set

    fun request(monotonicNanos: Long) = releasedAt.compareAndSet(null, monotonicNanos)
    fun requested(): Boolean = releasedAt.get() != null

    fun checkDeadline(now: Long) {
        val release = releasedAt.get() ?: return
        check(now - release <= DRAIN_TIMEOUT_NANOS) { "voice_capture_drain_timeout" }
    }

    fun resolve(timestamp: CaptureTimestamp?, alreadyDelivered: Long, now: Long): Long? {
        val release = releasedAt.get() ?: return null
        checkDeadline(now)
        samples?.let { return it }
        timestamp ?: return null
        require(timestamp.frames >= 0 && timestamp.monotonicNanos > 0) { "voice_capture_timestamp_invalid" }
        val delta = release - timestamp.monotonicNanos
        require(delta in -MAX_TIMESTAMP_DISTANCE_NANOS..MAX_TIMESTAMP_DISTANCE_NANOS) {
            "voice_capture_timestamp_stale"
        }
        // AudioRecord timestamps use the same MONOTONIC clock as System.nanoTime().
        // Floor, including negative deltas, excludes samples after the release boundary.
        // A release before the first source frame has no eligible samples.
        val relativeSamples = Math.floorDiv(delta * VoiceSampleLedger.SAMPLE_RATE, 1_000_000_000L)
        val cutoff = Math.addExact(timestamp.frames, relativeSamples).coerceAtLeast(0)
        require(cutoff in alreadyDelivered..VoiceSampleLedger.MAX_SAMPLES) { "voice_capture_cutoff_invalid" }
        samples = cutoff
        return cutoff
    }

    fun validSamples(readCount: Int, alreadyDelivered: Long): Int {
        require(readCount >= 0)
        val cutoff = samples ?: return readCount
        require(alreadyDelivered <= cutoff) { "voice_capture_cutoff_invalid" }
        return minOf(readCount.toLong(), cutoff - alreadyDelivered).toInt()
    }
}
