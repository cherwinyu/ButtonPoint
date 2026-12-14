package com.clickpilot.mobile

/** Decisions for the hold-to-talk button. A normal release must commit, not cancel. */
internal enum class VoiceHoldReleaseAction {
    IGNORE,
    FINISH_CAPTURE,
    MARK_PENDING_END,
    CANCEL,
}

internal object VoiceHoldPolicy {
    /** Finger-up or an accessibility stop, after the utterance was started. */
    fun onNormalRelease(state: VoiceState, alreadyEnding: Boolean): VoiceHoldReleaseAction {
        if (alreadyEnding) return VoiceHoldReleaseAction.IGNORE
        return when (state) {
            VoiceState.STARTING, VoiceState.RECORDING -> VoiceHoldReleaseAction.FINISH_CAPTURE
            VoiceState.WAITING -> VoiceHoldReleaseAction.MARK_PENDING_END
            VoiceState.STOPPING, VoiceState.FINISHING, VoiceState.IDLE, VoiceState.CANCELING ->
                VoiceHoldReleaseAction.IGNORE
        }
    }

    /**
     * Slide-off or an explicit cancel. Must not abort a normal finish that is
     * already draining or waiting for the host to commit text.
     */
    fun onCancelRequest(state: VoiceState, alreadyEnding: Boolean): VoiceHoldReleaseAction {
        if (alreadyEnding) return VoiceHoldReleaseAction.IGNORE
        return when (state) {
            VoiceState.WAITING, VoiceState.STARTING, VoiceState.RECORDING ->
                VoiceHoldReleaseAction.CANCEL
            VoiceState.STOPPING, VoiceState.FINISHING, VoiceState.IDLE, VoiceState.CANCELING ->
                VoiceHoldReleaseAction.IGNORE
        }
    }

}
