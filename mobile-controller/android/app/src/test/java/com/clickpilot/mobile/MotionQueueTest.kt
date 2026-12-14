package com.clickpilot.mobile

import org.junit.Assert.*
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class MotionQueueTest {
    @Test fun pointerCancelInvalidatesAlreadyPolledMovementButNotTheNextGesture() {
        val queue = MotionQueue<String>(8, eventDrivenTouchpad = true)
        assertTrue(queue.touchpad(MotionQueue.MotionKind.MOVE, 3, 0, 1))
        val owned = requireNotNull(queue.poll(0))
        queue.cancelPointerGesture(1)
        assertTrue(queue.touchpad(MotionQueue.MotionKind.MOVE, 4, 0, 2))
        assertTrue(queue.offer("end"))
        assertNull(queue.resolve(owned) { _, _, _ -> "stale" })
        val tail = requireNotNull(queue.poll(0)) as MotionQueue.Entry.Motion
        assertEquals(2L, tail.pointerGesture)
        assertEquals("4", queue.resolve(tail) { _, dx, _ -> dx.toString() })
        assertEquals("end", queue.resolve(requireNotNull(queue.poll(0))) { _, _, _ -> "unexpected" })
    }

    @Test fun continuousPcmTriggersHeartbeatBeforeReceiveWatchdogExpires() {
        val queue = MotionQueue<String>(4)
        val heartbeat = HeartbeatSchedule(0L)
        var pings = 0
        for (now in 20L..6_000L step 20L) {
            assertTrue(queue.offer("pcm"))
            var entry = heartbeat.poll(queue, now)
            if (entry == null) {
                pings++
                heartbeat.pingSent(now)
                entry = heartbeat.poll(queue, now)
            }
            assertEquals("pcm", queue.resolve(requireNotNull(entry)) { _, _, _ -> "move" })
        }
        assertEquals(12, pings)
    }

    private fun MotionQueue<String>.next(): String? =
        poll(0)?.let { resolve(it) { _, x, y -> "$x,$y" } }

    @Test fun onlyAdjacentUpdatesCoalesceAndSaturateBeforeAnAction() {
        val queue = MotionQueue<String>(5)
        val hand = queue.begin()
        queue.move(hand, 100, -90)
        queue.move(hand, 90, -80)
        assertTrue(queue.offer("click"))
        queue.move(hand, -10, 10) // Cannot merge this after-click movement into the pre-click packet.
        assertEquals("128,-128", queue.next())
        queue.move(hand, 3, 4)
        assertEquals("click", queue.next())
        assertEquals("3,4", queue.next())
        assertNull(queue.next())
    }

    @Test fun touchpadMergesOnlyAdjacentMatchingMotionAndKeepsClickInOrder() {
        val queue = MotionQueue<String>(6)
        val mouse = MotionQueue.MotionKind.MOVE
        val wheel = MotionQueue.MotionKind.SCROLL
        assertTrue(queue.touchpad(mouse, 9, 1))
        val polled = requireNotNull(queue.poll(0))
        assertTrue(queue.touchpad(mouse, 11, 3))
        assertTrue(queue.touchpad(wheel, 7, -5))
        assertTrue(queue.touchpad(wheel, 5, -7))
        assertTrue(queue.offer("click"))
        assertTrue(queue.touchpad(wheel, -2, 1))
        assertEquals("move:20,4", queue.resolve(polled) { kind, x, y -> "${kind.packetType}:$x,$y" })
        assertEquals("scroll:8,-8", queue.resolve(requireNotNull(queue.poll(0))) { kind, x, y -> "${kind.packetType}:$x,$y" })
        assertEquals("click", queue.next())
        assertEquals("-2,1", queue.next())
    }

    @Test fun anOrderedInputWakesPacedMotionWithoutOvertakingIt() {
        val queue = MotionQueue<String>(3)
        queue.touchpad(MotionQueue.MotionKind.MOVE, 9, 1)
        val motion = queue.poll(0) as MotionQueue.Entry.Motion
        val released = CountDownLatch(1)
        val writer = Thread {
            queue.awaitMotionSlot(motion, 5_000)
            released.countDown()
        }
        writer.start()
        try {
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2)
            while (writer.state != Thread.State.TIMED_WAITING && System.nanoTime() < deadline) {
                Thread.yield()
            }
            assertEquals(Thread.State.TIMED_WAITING, writer.state)
            assertTrue(queue.offer("click"))
            assertTrue(released.await(2, TimeUnit.SECONDS))
            assertEquals("9,1", queue.resolve(motion) { _, x, y -> "$x,$y" })
            assertEquals("click", queue.next())
        } finally {
            if (released.count > 0) queue.clearMotion()
            writer.join(2_000)
        }
    }

    @Test fun touchpadYieldsToOrderedInputAndPendingMotionCanBeCleared() {
        val queue = MotionQueue<String>(3)
        assertTrue(queue.touchpad(MotionQueue.MotionKind.MOVE, 9, 1))
        assertTrue(queue.touchpad(MotionQueue.MotionKind.SCROLL, 1, 0))
        assertTrue(queue.offer("voice_data"))
        assertTrue(queue.offer("click"))
        val polled = requireNotNull(queue.poll(0))
        queue.clearMotion()
        assertNull(queue.resolve(polled) { _, _, _ -> "stale" })
        assertEquals("voice_data", queue.next())
        assertEquals("click", queue.next())
    }

    @Test fun fastReleaseInvalidatesEvenAPolledFrameWithoutTouchingDiscreteInput() {
        val queue = MotionQueue<String>(4)
        val first = queue.begin()
        queue.move(first, 7, 8)
        val polled = requireNotNull(queue.poll(0))
        assertTrue(queue.offer("voice_end"))
        queue.stop(first)
        val next = queue.begin()
        queue.move(next, 3, 4)
        queue.move(first, 70, 80)
        queue.stop(first)
        assertNull(queue.resolve(polled) { _, _, _ -> "stale" })
        assertEquals("voice_end", queue.next())
        assertEquals("3,4", queue.next())
    }

    @Test fun neutralPausesOneGestureAndReplacingConnectionRejectsOldOwner() {
        val old = MotionQueue<String>(4)
        val hand = old.begin()
        old.move(hand, 6, 9)
        old.recenter(hand)
        assertNull(old.next())
        old.move(hand, 2, 1)
        assertEquals("2,1", old.next())
        old.clear()
        old.move(hand, 7, 8)
        assertNull(old.next())

        val fresh = MotionQueue<String>(4)
        val next = fresh.begin()
        fresh.move(hand, 7, 8)
        assertNull(fresh.next())
        fresh.move(next, 1, 1)
        assertEquals("1,1", fresh.next())
    }

    @Test fun eventDrivenReportsKeepReversalsCornersAndOrderedPackets() {
        val queue = MotionQueue<String>(12, eventDrivenTouchpad = true)
        val move = MotionQueue.MotionKind.MOVE
        assertTrue(queue.touchpad(move, 6, 3))
        assertTrue(queue.touchpad(move, 4, 2))
        assertTrue(queue.touchpad(move, 8, 8)) // Same quadrant, changed slope.
        assertTrue(queue.touchpad(move, -2, -2))
        assertTrue(queue.offer("click"))
        assertTrue(queue.touchpad(move, -1, -1))
        queue.endTouchpadGesture()
        assertTrue(queue.touchpad(move, -1, -1))
        assertEquals(listOf("10,5", "8,8", "-2,-2", "click", "-1,-1", "-1,-1"),
            List(6) { queue.next() })
    }

    @Test fun eventDrivenSplitsOversizedMotionWithoutClippingOrPartialAdmission() {
        val queue = MotionQueue<String>(3, eventDrivenTouchpad = true)
        val move = MotionQueue.MotionKind.MOVE
        assertFalse(queue.touchpad(move, Int.MIN_VALUE, -127))
        assertNull(queue.next())
        assertTrue(queue.touchpad(move, 255, -7))
        assertFalse(queue.touchpad(move, -33, 0))
        assertTrue(queue.offer("pcm"))
        assertFalse(queue.offer("queue full"))
        assertEquals("127,-3", queue.next())
        assertEquals("128,-4", queue.next())
        assertEquals("pcm", queue.next())
    }

    @Test fun eventDrivenRejectsAnExpiredMotionPolledByTheWriter() {
        var now = 5L
        val queue = MotionQueue<String>(4, eventDrivenTouchpad = true, clockMillis = { now })
        assertTrue(queue.touchpad(MotionQueue.MotionKind.MOVE, 3, 2))
        val entry = requireNotNull(queue.poll(0))
        now += 121
        assertThrows(MotionQueue.StaleTouchpadMotion::class.java) {
            queue.resolve(entry) { _, _, _ -> "expired" }
        }
    }

    @Test fun candidateAccumulatesFractionalMotionAndKeepsLargeSourceDeltas() {
        val motion = MotionAccumulator(keepWholeDelta = true)
        assertEquals(0 to 0, motion.step(.75f, -.75f, 1))
        assertEquals(256 to -1, motion.step(255.5f, -.5f, 1))
        assertEquals(1 to -1, motion.step(.75f, -.75f, 1))
        assertEquals(0 to 0, motion.step(800f, 800f, 2, contactsChanged = true))
        assertEquals(100 to -100, motion.step(800f, -800f, 2))
    }

    @Test fun aSlowWriterPreservesTheDiscreteQueueBudget() {
        val queue = MotionQueue<String>(3)
        val hand = queue.begin()
        queue.move(hand, 5, 6)
        for (i in 1..3) assertTrue(queue.offer("voice$i"))
        queue.move(hand, 5, 6)
        assertFalse(queue.offer("overflow"))
        queue.removePackets { it == "voice2" }
        queue.move(hand, 9, 2)
        assertTrue(queue.offer("voice_end"))
        assertEquals("voice1", queue.next())
        assertEquals("voice3", queue.next())
        assertEquals("voice_end", queue.next())
        assertNull(queue.next())
    }

    @Test fun canceledAndZeroNetMotionNeverAllocateWireSequence() {
        val queue = MotionQueue<String>(3)
        val hand = queue.begin()
        queue.move(hand, 2, -2)
        queue.move(hand, -2, 2)
        assertNull(queue.next())
        queue.move(hand, 3, 4)
        queue.stop()
        queue.move(hand, 3, 4)
        assertNull(queue.next())
    }

    @Test fun leavingControllerInvalidatesPolledAndQueuedInputButKeepsCleanupAndProfile() {
        val queue = MotionQueue<String>(8)
        queue.offer("action")
        val alreadyPolled = requireNotNull(queue.poll(0))
        queue.offer("voice_data")
        queue.offer("voice_cancel")
        queue.offer("config_update")
        val hand = queue.begin()
        queue.move(hand, 9, 3)
        queue.stop()
        queue.removePackets { it == "action" || it == "voice_data" }
        assertNull(queue.resolve(alreadyPolled) { _, _, _ -> "motion" })
        queue.move(hand, 9, 3)
        assertEquals("voice_cancel", queue.next())
        assertEquals("config_update", queue.next())
        assertNull(queue.next())
        queue.offer("fresh action")
        assertEquals("fresh action", queue.next())
    }

    @Test fun disconnectInvalidatesAlreadyPolledPacketWithoutChangingNewQueue() {
        val old = MotionQueue<String>(2)
        old.offer("click")
        val alreadyPolled = requireNotNull(old.poll(0))
        old.clear()
        val fresh = MotionQueue<String>(2)
        fresh.offer("new click")
        assertNull(old.resolve(alreadyPolled) { _, _, _ -> "motion" })
        assertEquals("new click", fresh.next())
    }
}
