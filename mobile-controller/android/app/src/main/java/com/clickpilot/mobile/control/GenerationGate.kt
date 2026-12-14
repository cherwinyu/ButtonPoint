package com.clickpilot.mobile.control

import com.clickpilot.mobile.MotionQueue

/**
 * Every queued entry keeps the connection and control identity it was admitted with.
 * The final writer checks that saved identity, not whatever the writer happens to be now.
 */
class GenerationGate<T : Any>(
    val queue: MotionQueue<T>,
    private val live: (WriteIdentity) -> Boolean,
) {
    data class WriteIdentity(val computerId: String, val connectionGeneration: Int, val epoch: Int)

    private var held: MotionQueue.Entry<T>? = null

    fun offer(packet: T, at: WriteIdentity, inputGeneration: Int = -1): Boolean {
        if (!live(at)) return false
        return queue.offer(packet, at, inputGeneration)
    }

    fun offerMotion(
        kind: MotionQueue.MotionKind,
        dx: Int,
        dy: Int,
        at: WriteIdentity,
        inputGeneration: Int = -1,
    ): Boolean {
        if (!live(at)) return false
        return queue.touchpad(kind, dx, dy, identity = at, inputGeneration = inputGeneration)
    }

    fun poll(): MotionQueue.Entry<T>? {
        val entry = queue.poll(0) ?: return null
        val identity = identityOf(entry)
        if (identity == null || !live(identity)) {
            queue.abandon(entry)
            return null
        }
        held = entry
        return entry
    }

    fun heldLive(): Boolean {
        val entry = held ?: return false
        val identity = identityOf(entry) ?: return false
        return live(identity)
    }

    fun consumeHeld(motion: (MotionQueue.MotionKind, Int, Int) -> T): T? {
        val entry = held ?: return null
        held = null
        return queue.resolve(entry, motion)
    }

    fun commitHeld(): Boolean {
        val entry = held ?: return false
        held = null
        val identity = identityOf(entry) ?: return false
        return live(identity)
    }

    private fun identityOf(entry: MotionQueue.Entry<T>): WriteIdentity? = when (entry) {
        is MotionQueue.Entry.Packet -> entry.controlIdentity as? WriteIdentity
        is MotionQueue.Entry.Motion -> entry.controlIdentity as? WriteIdentity
    }
}
