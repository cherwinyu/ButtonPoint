package com.clickpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class CaptureCutoffTest {
    @Test fun releaseDuringReadKeepsTheValidPartialTailOnly() {
        val cutoff = CaptureCutoff()
        assertTrue(cutoff.request(1_000_000_000L))
        assertFalse(cutoff.request(1_010_000_000L))
        assertEquals(451L, cutoff.resolve(CaptureTimestamp(611, 1_010_000_000L), 320, 1_020_000_000L))
        assertEquals(131, cutoff.validSamples(320, 320))
        assertEquals(0, cutoff.validSamples(320, 451))
    }

    @Test fun timestampBeforeReleaseProjectsToTheSourceCutoff() {
        val cutoff = CaptureCutoff().apply { request(1_010_000_000L) }
        assertEquals(480L, cutoff.resolve(CaptureTimestamp(320, 1_000_000_000L), 320, 1_020_000_000L))
        assertEquals(160, cutoff.validSamples(320, 320))
    }

    @Test fun unavailableTimestampExpiresInsteadOfClaimingCompleteness() {
        val cutoff = CaptureCutoff().apply { request(1_000_000_000L) }
        assertNull(cutoff.resolve(null, 320, 1_010_000_000L))
        assertThrows(IllegalStateException::class.java) {
            cutoff.resolve(null, 320, 1_000_000_000L + CaptureCutoff.DRAIN_TIMEOUT_NANOS + 1)
        }
    }

    @Test fun timestampCannotEraseAlreadySentSamplesOrGrowPastTheLimit() {
        val cutoff = CaptureCutoff().apply { request(1_000_000_000L) }
        assertThrows(IllegalArgumentException::class.java) {
            cutoff.resolve(CaptureTimestamp(319, 1_000_000_000L), 320, 1_010_000_000L)
        }
        assertThrows(IllegalArgumentException::class.java) {
            cutoff.resolve(CaptureTimestamp(VoiceSampleLedger.MAX_SAMPLES + 1, 1_000_000_000L), 320, 1_010_000_000L)
        }
    }

    @Test fun negativeFractionalSampleDeltaIsFloored() {
        val cutoff = CaptureCutoff().apply { request(1_000_000_000L) }
        assertEquals(319L, cutoff.resolve(CaptureTimestamp(320, 1_000_000_001L), 0, 1_010_000_000L))
    }

    @Test fun releaseBeforeFirstSourceSampleResolvesToZero() {
        val cutoff = CaptureCutoff().apply { request(1_000_000_000L) }
        assertEquals(0L, cutoff.resolve(CaptureTimestamp(320, 1_060_000_000L), 0, 1_060_000_000L))
        assertEquals(0, cutoff.validSamples(320, 0))
    }
}
