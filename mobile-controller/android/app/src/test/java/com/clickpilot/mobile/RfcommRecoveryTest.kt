package com.clickpilot.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import com.clickpilot.mobile.RfcommRecovery.Step

class RfcommRecoveryTest {
    @Test fun longRadioOutageLeavesAllSixConnectAttempts() {
        val recovery = RfcommRecovery()
        assertEquals(Step.WAIT_FOR_RADIO, recovery.step(1000, false))
        assertEquals(Step.WAIT_FOR_RADIO, recovery.step(60000, false))
        assertEquals(0, recovery.attempts)
        repeat(6) { assertEquals(Step.CONNECT, recovery.step(60500L + it * 8000, true)) }
        assertEquals(Step.EXHAUSTED, recovery.step(120000, true))
    }

    @Test fun recoveredRadioCannotExtendItsOwnDeadline() {
        val recovery = RfcommRecovery()
        assertEquals(Step.WAIT_FOR_RADIO, recovery.step(1000, false))
        assertEquals(Step.CONNECT, recovery.step(30000, true))
        assertEquals(Step.WAIT_FOR_RADIO, recovery.step(60000, false))
        assertEquals(Step.EXHAUSTED, recovery.step(61000, true))
    }

    @Test fun missingBondNeedsConfirmationAndIsStillBounded() {
        val recovery = RfcommRecovery()
        assertTrue(recovery.retryMissingBond())
        assertFalse(recovery.retryMissingBond())
        assertEquals(Step.WAIT_FOR_RADIO, recovery.step(1000, false))
        assertTrue(recovery.retryMissingBond())
    }
}
