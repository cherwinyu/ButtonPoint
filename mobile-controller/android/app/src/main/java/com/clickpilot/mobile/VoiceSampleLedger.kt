package com.clickpilot.mobile

import java.security.MessageDigest

/** Counts the exact raw PCM16 LE admitted by one producer, before gain or resampling. */
internal class VoiceSampleLedger {
    companion object {
        const val SAMPLE_RATE = 16000
        const val MAX_SAMPLES = 60L * SAMPLE_RATE
    }

    private val digest = MessageDigest.getInstance("SHA-256")
    var totalSamples = 0L
        private set
    var frameCount = 0L
        private set
    private var completed: VoiceEndSummary? = null

    fun append(pcm: ByteArray): VoiceFrameIdentity {
        check(completed == null) { "voice_ledger_closed" }
        require(pcm.isNotEmpty() && pcm.size <= 1920 && pcm.size % 2 == 0) { "voice_pcm_invalid" }
        val count = pcm.size / 2
        require(totalSamples + count <= MAX_SAMPLES) { "voice_limit" }
        val identity = VoiceFrameIdentity(frameCount, totalSamples, count)
        digest.update(pcm)
        totalSamples += count
        frameCount += 1
        return identity
    }

    fun finish(sourceCutoffSamples: Long = totalSamples, cutoffMethod: String = "queue"): VoiceEndSummary {
        require(sourceCutoffSamples == totalSamples) { "voice_source_incomplete" }
        completed?.let { return it }
        val hash = digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
        return VoiceEndSummary(frameCount, totalSamples, hash, sourceCutoffSamples, cutoffMethod)
            .also { completed = it }
    }
}

internal data class VoiceFrameIdentity(val sequence: Long, val sampleOffset: Long, val sampleCount: Int)

/** Produced after microphone release, independently compared with the transport ledger. */
data class VoiceEndSummary(
    val frameCount: Long,
    val totalSamples: Long,
    val pcmSha256: String,
    val sourceCutoffSamples: Long,
    val cutoffMethod: String,
) {
    internal fun agreesWith(other: VoiceEndSummary): Boolean =
        frameCount == other.frameCount && totalSamples == other.totalSamples &&
            pcmSha256 == other.pcmSha256 && sourceCutoffSamples == totalSamples &&
            other.sourceCutoffSamples == other.totalSamples
}
