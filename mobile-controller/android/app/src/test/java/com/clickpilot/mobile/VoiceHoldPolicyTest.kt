package com.clickpilot.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceHoldPolicyTest {
    @Test fun normalReleaseFinishesAsSoonAsTheCaptureOwnerExists() {
        for (state in listOf(VoiceState.STARTING, VoiceState.RECORDING)) {
            assertEquals(VoiceHoldReleaseAction.FINISH_CAPTURE, VoiceHoldPolicy.onNormalRelease(state, false))
        }
    }

    @Test fun normalReleaseBeforeReadyKeepsTheBoundaryForTheFutureCapture() {
        assertEquals(VoiceHoldReleaseAction.MARK_PENDING_END, VoiceHoldPolicy.onNormalRelease(VoiceState.WAITING, false))
    }

    @Test fun aSecondPressMustNotCancelAnInFlightNormalFinish() {
        for (state in listOf(
            VoiceState.WAITING, VoiceState.STARTING, VoiceState.RECORDING,
            VoiceState.STOPPING, VoiceState.FINISHING,
        )) {
            assertEquals(
                "repeat press in $state must not abort commit",
                VoiceHoldReleaseAction.IGNORE,
                VoiceHoldPolicy.onNormalRelease(state, alreadyEnding = true),
            )
            assertEquals(
                "cancel/slide during $state commit must be ignored",
                VoiceHoldReleaseAction.IGNORE,
                VoiceHoldPolicy.onCancelRequest(state, alreadyEnding = true),
            )
        }
    }

    @Test fun slideOffStillCancelsBeforeANormalReleaseIsArmed() {
        for (state in listOf(VoiceState.WAITING, VoiceState.STARTING, VoiceState.RECORDING)) {
            assertEquals(
                VoiceHoldReleaseAction.CANCEL,
                VoiceHoldPolicy.onCancelRequest(state, alreadyEnding = false),
            )
        }
    }

    @Test fun idleAndCancelingStayIgnored() {
        for (state in listOf(VoiceState.IDLE, VoiceState.CANCELING)) {
            assertEquals(VoiceHoldReleaseAction.IGNORE, VoiceHoldPolicy.onNormalRelease(state, false))
            assertEquals(VoiceHoldReleaseAction.IGNORE, VoiceHoldPolicy.onCancelRequest(state, false))
        }
    }
}
