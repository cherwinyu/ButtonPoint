package com.clickpilot.mobile

/** Bounds radio availability separately from the number and lifetime of socket attempts. */
internal class RfcommRecovery {
    enum class Step { WAIT_FOR_RADIO, CONNECT, EXHAUSTED }

    var attempts = 0
        private set
    var waitingForRadio = false
        private set
    private var radioDeadline: Long? = null
    private var bondMissing = false

    fun backoffMs(): Long? = RETRY_DELAYS_MS.getOrNull(attempts)

    fun step(now: Long, radioOn: Boolean): Step {
        if (backoffMs() == null) return Step.EXHAUSTED
        if (!radioOn) {
            val deadline = radioDeadline ?: (now + RADIO_WAIT_MS).also { radioDeadline = it }
            waitingForRadio = true
            bondMissing = false
            return if (now < deadline) Step.WAIT_FOR_RADIO else Step.EXHAUSTED
        }
        if (waitingForRadio && radioDeadline?.let { now >= it } == true) return Step.EXHAUSTED
        waitingForRadio = false
        attempts++
        return Step.CONNECT
    }

    // The adapter can report ON before the temporary bond snapshot is available.
    // Require a second failed lookup; never open a socket without a bonded peer.
    fun retryMissingBond(): Boolean {
        val retry = !bondMissing
        bondMissing = true
        return retry
    }

    fun bondVerified() {
        bondMissing = false
    }

    private companion object {
        const val RADIO_WAIT_MS = 60_000L
        val RETRY_DELAYS_MS = longArrayOf(350, 700, 1400, 2400, 4000, 4000)
    }
}
