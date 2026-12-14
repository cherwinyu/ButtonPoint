package com.clickpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class VoiceSampleLedgerTest {
    @Test fun aShortLastFramePreservesRawBytesAndIndependentSourceSummary() {
        val source = VoiceSampleLedger()
        val queued = VoiceSampleLedger()
        val first = byteArrayOf(1, 2, 3, 4)
        assertEquals(VoiceFrameIdentity(0, 0, 2), source.append(first))
        queued.append(first.copyOf())
        first[0] = 99 // Neither ledger retains a mutable reference to the producer's buffer.
        assertEquals(VoiceFrameIdentity(1, 2, 1), source.append(byteArrayOf(5, 6)))
        queued.append(byteArrayOf(5, 6))
        val summary = source.finish(3, "audio_timestamp")
        assertEquals(2L, summary.frameCount)
        assertEquals(3L, summary.totalSamples)
        assertEquals("7192385c3c0605de55bb9476ce1d90748190ecb32a8eed7f5207b30cf6a1fe89", summary.pcmSha256)
        assertTrue(summary.agreesWith(queued.finish()))
        assertThrows(IllegalStateException::class.java) { source.append(byteArrayOf(7, 8)) }
    }

    @Test fun missingSourceTailCannotBecomeACompleteReceivedSubset() {
        val source = VoiceSampleLedger().apply { append(byteArrayOf(1, 2, 3, 4)) }.finish(2, "audio_timestamp")
        val incomplete = VoiceSampleLedger().apply { append(byteArrayOf(1, 2)) }.finish()
        assertFalse(source.agreesWith(incomplete))
        assertThrows(IllegalArgumentException::class.java) { VoiceSampleLedger().finish(1) }
    }

    @Test fun corruptionWithIdenticalCountsIsRejected() {
        val source = VoiceSampleLedger().apply { append(byteArrayOf(1, 2)) }.finish()
        val changed = VoiceSampleLedger().apply { append(byteArrayOf(1, 3)) }.finish()
        assertFalse(source.agreesWith(changed))
    }

    @Test fun oddEmptyAndOversizedFramesAreNotCounted() {
        val ledger = VoiceSampleLedger()
        for (invalid in listOf(byteArrayOf(), byteArrayOf(1), ByteArray(1922))) {
            assertThrows(IllegalArgumentException::class.java) { ledger.append(invalid) }
        }
        assertEquals(0L, ledger.totalSamples)
        assertEquals(0L, ledger.frameCount)
    }
}
