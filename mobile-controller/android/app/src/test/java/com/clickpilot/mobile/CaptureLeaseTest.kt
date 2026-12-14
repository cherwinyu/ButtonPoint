package com.clickpilot.mobile

import android.app.Application
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class CaptureLeaseTest {
    private val app: Application = RuntimeEnvironment.getApplication()

    @Test fun recreatedActivityWaitsForReleaseAndOldActivityCannotCancelItsSuccessor() {
        val firstLease = CaptureLease()
        val nextLease = CaptureLease()
        val first = PcmCapture(app, firstLease)
        val next = PcmCapture(app, nextLease)
        val firstStop = requireNotNull(firstLease.acquire())
        try {
            first.cancel()
            assertTrue(firstStop.get())
            assertTrue(next.isBusy())
            assertFalse(next.start({}, { true }, {}))
        } finally {
            firstLease.finish(firstStop, released = true)
        }

        assertFalse(next.isBusy())
        val nextStop = requireNotNull(nextLease.acquire())
        try {
            first.cancel()
            firstLease.finish(firstStop, released = true)
            assertFalse(nextStop.get())
            assertTrue(next.isBusy())
            next.cancel()
            assertTrue(nextStop.get())
        } finally {
            nextLease.finish(nextStop, released = true)
        }
    }

    @Test fun unconfirmedReleaseBlocksFreshCaptureAcrossActivityRecreation() {
        val slot = AtomicReference<AtomicBoolean?>()
        val firstLease = CaptureLease(slot)
        val first = PcmCapture(app, firstLease)
        val firstStop = requireNotNull(firstLease.acquire())
        first.cancel()
        firstLease.finish(firstStop, released = false)

        val next = PcmCapture(app, CaptureLease(slot))
        assertTrue(next.isBusy())
        assertFalse(next.start({}, { true }, {}))
        first.cancel()
        firstLease.finish(firstStop, released = true)
        assertTrue(next.isBusy())
    }
}
