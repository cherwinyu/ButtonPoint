package com.clickpilot.mobile

import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit

/** A busy audio queue still needs a ping so that the peer sends a liveness reply. */
internal class HeartbeatSchedule(start: Long) {
    private var nextPing = start + 500L
    fun <T : Any> poll(queue: MotionQueue<T>, now: Long): MotionQueue.Entry<T>? {
        val wait = (nextPing - now).coerceIn(0L, 500L)
        return if (wait == 0L) null else queue.poll(wait)
    }
    fun pingSent(now: Long) { nextPing = now + 500L }
}

/** One writer per connection. Coalesce adjacent motion up to its dispatch boundary. */
class MotionQueue<T : Any>(
    capacity: Int,
    private val eventDrivenTouchpad: Boolean = false,
    private val clockMillis: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    class StaleTouchpadMotion : IllegalStateException("stale touchpad motion")

    private companion object {
        const val MAX_TOUCHPAD_AGE_MS = 120L
    }

    class Gesture
    enum class MotionKind(val packetType: String, val limit: Int) {
        MOVE("move", 128), SCROLL("scroll", 8),
    }
    sealed interface Entry<out T> {
        class Packet<T>(val value: T) : Entry<T> {
            var controlIdentity: Any? = null
            var inputGeneration: Int = -1
        }
        class Motion(val kind: MotionKind, x: Int, y: Int, val touchTimeMillis: Long? = null, val pointerGesture: Long? = null) : Entry<Nothing> {
            var controlIdentity: Any? = null
            var inputGeneration: Int = -1
            var dx = x.coerceIn(-kind.limit, kind.limit)
                private set
            var dy = y.coerceIn(-kind.limit, kind.limit)
                private set
            var canMerge = true

            fun canAppendExactly(x: Int, y: Int): Boolean =
                Integer.signum(dx) == Integer.signum(x) && Integer.signum(dy) == Integer.signum(y) &&
                    dx.toLong() * y == dy.toLong() * x &&
                    dx.toLong() + x in -kind.limit.toLong()..kind.limit.toLong() &&
                    dy.toLong() + y in -kind.limit.toLong()..kind.limit.toLong()

            fun add(x: Int, y: Int) {
                dx = (dx + x.coerceIn(-kind.limit, kind.limit)).coerceIn(-kind.limit, kind.limit)
                dy = (dy + y.coerceIn(-kind.limit, kind.limit)).coerceIn(-kind.limit, kind.limit)
            }
        }
    }

    private val entries = ArrayBlockingQueue<Entry<T>>(capacity)
    private val motionWake = ArrayBlockingQueue<Unit>(1)
    // Includes a packet already polled by the writer until it crosses the dispatch boundary.
    private val undispatched = mutableSetOf<Entry.Packet<T>>()
    private var owner: Gesture? = null
    private var pending: Entry.Motion? = null
    private val touchpadEntries = mutableSetOf<Entry.Motion>()
    private var touchpadTail: Entry.Motion? = null

    @Synchronized fun begin(): Gesture {
        discardPending()
        return Gesture().also { owner = it }
    }

    @Synchronized fun recenter(gesture: Gesture) {
        if (owner === gesture) discardPending()
    }

    @Synchronized fun stop(gesture: Gesture? = null) {
        if (gesture != null && owner !== gesture) return
        discardPending()
        owner = null
    }

    private fun discardPending() {
        pending?.let {
            entries.remove(it)
            motionWake.offer(Unit)
        }
        pending = null
    }

    @Synchronized fun move(gesture: Gesture, dx: Int, dy: Int) {
        if (owner !== gesture || (dx == 0 && dy == 0)) return
        val entry = pending
        if (entry == null) {
            if (entries.remainingCapacity() > 1) {
                val next = Entry.Motion(MotionKind.MOVE, dx, dy)
                entries.add(next)
                pending = next
                touchpadTail = null
            }
        } else if (entry.canMerge) {
            entry.add(dx, dy)
        }
    }

    @Synchronized fun touchpad(
        kind: MotionKind,
        dx: Int,
        dy: Int,
        pointerGesture: Long? = null,
        identity: Any? = null,
        inputGeneration: Int = -1,
    ): Boolean {
        if (dx == 0 && dy == 0) return true
        if (eventDrivenTouchpad) return offerExactTouchpad(kind, dx, dy, pointerGesture, identity, inputGeneration)
        val tail = touchpadTail
        if (
            tail?.kind == kind && (identity == null || tail.controlIdentity == identity) &&
            (inputGeneration < 0 || tail.inputGeneration == inputGeneration)
        ) {
            tail.add(dx, dy)
        } else {
            if (entries.remainingCapacity() <= 1) return false
            val next = Entry.Motion(kind, dx, dy)
            next.controlIdentity = identity
            next.inputGeneration = inputGeneration
            entries.add(next)
            touchpadEntries.add(next)
            touchpadTail = next
            pending?.canMerge = false
        }
        return true
    }

    private fun offerExactTouchpad(
        kind: MotionKind,
        dx: Int,
        dy: Int,
        pointerGesture: Long?,
        identity: Any? = null,
        inputGeneration: Int = -1,
    ): Boolean {
        val tail = touchpadTail
        if (tail?.kind == kind && tail.pointerGesture == pointerGesture && tail.canAppendExactly(dx, dy) &&
            (identity == null || tail.controlIdentity == identity) &&
            (inputGeneration < 0 || tail.inputGeneration == inputGeneration)
        ) {
            tail.add(dx, dy)
            return true
        }
        val maxAxis = maxOf(kotlin.math.abs(dx.toLong()), kotlin.math.abs(dy.toLong()))
        val chunks = (maxAxis + kind.limit - 1) / kind.limit
        // Reserve one slot for ordered control. Admission is all-or-nothing.
        if (chunks > entries.remainingCapacity() - 1) return false
        val stamp = clockMillis()
        var x = 0
        var y = 0
        for (index in 1L..chunks) {
            val nextX = (dx.toLong() * index / chunks).toInt()
            val nextY = (dy.toLong() * index / chunks).toInt()
            val next = Entry.Motion(kind, nextX - x, nextY - y, stamp, pointerGesture)
            next.controlIdentity = identity
            next.inputGeneration = inputGeneration
            entries.add(next)
            touchpadEntries.add(next)
            touchpadTail = next
            x = nextX
            y = nextY
        }
        pending?.canMerge = false
        return true
    }

    @Synchronized fun endTouchpadGesture() {
        touchpadTail = null
    }

    /** Drop an entry the writer already took when its identity is no longer live. */
    @Synchronized fun abandon(entry: Entry<T>) {
        when (entry) {
            is Entry.Packet -> undispatched.remove(entry)
            is Entry.Motion -> {
                if (entry === pending) pending = null
                touchpadEntries.remove(entry)
                if (entry === touchpadTail) touchpadTail = null
            }
        }
        entries.remove(entry)
    }

    @Synchronized fun cancelPointerGesture(gesture: Long) {
        val canceled = touchpadEntries.filter { it.pointerGesture == gesture }
        canceled.forEach { entries.remove(it) }
        touchpadEntries.removeAll(canceled.toSet())
        if (touchpadTail?.pointerGesture == gesture) touchpadTail = null
        motionWake.offer(Unit)
    }

    @Synchronized fun clearMotion() {
        stop()
        touchpadEntries.forEach { entries.remove(it) }
        touchpadEntries.clear()
        touchpadTail = null
        motionWake.offer(Unit)
    }

    @Synchronized fun offer(packet: T, identity: Any? = null, inputGeneration: Int = -1): Boolean {
        val value = Entry.Packet(packet)
        value.controlIdentity = identity
        value.inputGeneration = inputGeneration
        if (!entries.offer(value)) {
            if (eventDrivenTouchpad) return false
            // A slow writer may lose pointer motion; preserve space for ordered input and audio.
            discardPending()
            if (entries.remainingCapacity() == 0) {
                // The writer may already have polled the oldest entry.
                val oldest = touchpadEntries.firstOrNull { entries.remove(it) }
                if (oldest != null) touchpadEntries.remove(oldest)
            }
            if (!entries.offer(value)) return false
        }
        undispatched.add(value)
        pending?.canMerge = false
        touchpadTail = null
        motionWake.offer(Unit)
        return true
    }

    /** Let new motion merge while pacing; an ordered packet can dispatch immediately behind it. */
    fun awaitMotionSlot(entry: Entry.Motion, delayMillis: Long) {
        if (delayMillis <= 0) return
        val shouldWait = synchronized(this) {
            motionWake.clear()
            (entry === pending || entry in touchpadEntries) && entries.none { it is Entry.Packet }
        }
        if (shouldWait) motionWake.poll(delayMillis, TimeUnit.MILLISECONDS)
    }

    fun poll(timeoutMillis: Long): Entry<T>? = entries.poll(timeoutMillis, TimeUnit.MILLISECONDS)

    /** A canceled motion can already have been polled when the UI invalidates its gesture. */
    @Synchronized fun resolve(entry: Entry<T>, motion: (MotionKind, Int, Int) -> T): T? {
        return when (entry) {
            is Entry.Packet -> if (undispatched.remove(entry)) entry.value else null
            is Entry.Motion -> {
                if (entry === pending) pending = null
                else if (!touchpadEntries.remove(entry)) return null
                if (entry === touchpadTail) touchpadTail = null
                val touchTime = entry.touchTimeMillis
                if (touchTime != null && clockMillis() - touchTime > MAX_TOUCHPAD_AGE_MS) {
                    throw StaleTouchpadMotion()
                }
                if (entry.dx == 0 && entry.dy == 0) null else motion(entry.kind, entry.dx, entry.dy)
            }
        }
    }

    @Synchronized fun removePackets(predicate: (T) -> Boolean) {
        val iterator = undispatched.iterator()
        while (iterator.hasNext()) {
            val packet = iterator.next()
            if (predicate(packet.value)) {
                iterator.remove()
                entries.remove(packet)
            }
        }
    }

    @Synchronized fun clear() {
        entries.clear()
        undispatched.clear()
        touchpadEntries.clear()
        touchpadTail = null
        pending = null
        owner = null
        motionWake.offer(Unit)
    }
}
