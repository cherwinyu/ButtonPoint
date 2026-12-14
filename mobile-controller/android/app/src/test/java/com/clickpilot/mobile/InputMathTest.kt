package com.clickpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class InputMathTest {
    @Test fun touchpadHistoryCannotReplayPreviousSamples() {
        val cursor = TouchpadSampleCursor(10, 50f, 0f)
        assertEquals(3f to 0f, cursor.accept(12, 53f, 0f, historical = true))
        assertEquals(4f to 0f, cursor.accept(15, 57f, 0f))
        assertNull(cursor.accept(12, 53f, 0f, historical = true))
        assertNull(cursor.accept(15, 56f, 0f, historical = true))
        assertEquals(-6f to 0f, cursor.accept(18, 51f, 0f, historical = true))
        assertEquals(-1f to 0f, cursor.accept(20, 50f, 0f))
    }

    @Test fun actualReleaseCanAdvanceAtTheSameMillisecondWithoutRepeatedPosition() {
        val cursor = TouchpadSampleCursor(10, 0f, 0f)
        assertEquals(1f to 2f, cursor.accept(11, 1f, 2f))
        assertEquals(2f to 0f, cursor.accept(11, 3f, 2f))
        assertNull(cursor.accept(11, 3f, 2f))
    }

    @Test fun onlyTheCentralDiskCanStartTheStick() {
        assertTrue(PointingStickMotion.contains(28f, 28f, 56, 56))
        assertTrue(PointingStickMotion.contains(28f, 0f, 56, 56))
        assertFalse(PointingStickMotion.contains(3f, 3f, 56, 56))
        assertFalse(PointingStickMotion.contains(58f, 28f, 56, 56))
    }
    @Test fun heldDirectionUsesElapsedTimeAcrossRefreshRates() {
        fun displacement(hz: Int): Pair<Int, Int> {
            val stick = PointingStickMotion()
            assertTrue(stick.deflect(32f, -32f))
            var x = 0; var y = 0; var previous = 0L
            for (i in 1..hz) {
                val now = i * 1_000_000_000L / hz
                val delta = stick.step(now - previous)
                x += delta.first; y += delta.second
                previous = now
            }
            return x to y
        }
        val sixty = displacement(60)
        val fast = displacement(120)
        assertTrue(sixty.first in 847..849)
        assertEquals(-sixty.first, sixty.second)
        assertTrue(kotlin.math.abs(sixty.first - fast.first) <= 1)
        assertTrue(kotlin.math.abs(sixty.second - fast.second) <= 1)
    }
    @Test fun softPushAccumulatesButReturningToNeutralClearsResidual() {
        val stick = PointingStickMotion()
        assertFalse(stick.deflect(4f, 0f))
        assertEquals(0 to 0, stick.step(20_000_000))
        assertTrue(stick.deflect(11f, 0f)) // 75 pixels per second at one quarter deflection.
        assertEquals(0 to 0, stick.step(10_000_000))
        assertFalse(stick.deflect(0f, 0f))
        assertTrue(stick.deflect(11f, 0f))
        assertEquals(0 to 0, stick.step(10_000_000))
        assertEquals(1 to 0, stick.step(10_000_000))
    }
    @Test fun delayedFrameAndSaturatedStickNeverCatchUpLater() {
        val stick = PointingStickMotion()
        stick.deflect(-1000f, 0f)
        assertEquals(-48 to 0, stick.step(2_000_000_000))
        assertEquals(-12 to 0, stick.step(10_000_000))
        assertEquals(0 to 0, stick.step(-10))
    }
    @Test fun fractionalMotionAccumulates() {
        val motion = MotionAccumulator()
        assertEquals(0 to 0, motion.step(.6f, .6f, 1))
        assertEquals(1 to 1, motion.step(.6f, .6f, 1))
    }
    @Test fun twoFingerScrollIsSeparateAndDownPositive() {
        val motion = MotionAccumulator()
        motion.step(.9f, .9f, 1)
        assertEquals(1 to 1, motion.step(8f, 8f, 2))
        assertEquals(0 to 0, motion.step(.2f, .2f, 1))
    }
    @Test fun outliersBoundAndNeverReplay() {
        val motion = MotionAccumulator()
        assertEquals(128 to -128, motion.step(50000f, -50000f, 1))
        assertEquals(0 to 0, motion.step(0f, 0f, 1))
        assertEquals(8 to 8, motion.step(50000f, 50000f, 2))
        assertEquals(0 to 0, motion.step(0f, 0f, 2))
    }
    @Test fun newGestureDoesNotReuseResidual() {
        MotionAccumulator().step(.9f, .9f, 1)
        assertEquals(0 to 0, MotionAccumulator().step(.2f, .2f, 1))
    }
    @Test fun contactChangesDiscardOnlyTheAmbiguousFrame() {
        val motion = MotionAccumulator()
        assertEquals(0 to 0, motion.step(.9f, 0f, 1))
        assertEquals(0 to 0, motion.step(20f, 0f, 2, contactsChanged = true))
        assertEquals(1 to 0, motion.step(12f, 0f, 2))
        assertEquals(0 to 0, motion.step(20f, 0f, 1, contactsChanged = true))
        assertEquals(0 to 0, motion.step(0f, 0f, 1))
        assertEquals(5 to 0, motion.step(5f, 0f, 1))
    }
    @Test fun pcmHasExplicitEndianAndExactReadLength() {
        assertArrayEquals(byteArrayOf(0x34, 0x12, -1, -1, 0, -128), pcm16LittleEndian(shortArrayOf(0x1234, -1, Short.MIN_VALUE, 7), 3))
        assertEquals(640, pcm16LittleEndian(ShortArray(320), 320).size)
    }
    @Test(expected = IllegalArgumentException::class) fun oversizedPcmRejected() { pcm16LittleEndian(ShortArray(961), 961) }
    @Test(expected = IllegalArgumentException::class) fun nonfiniteMotionRejected() { MotionAccumulator().step(Float.NaN, 0f, 1) }
    @Test(expected = IllegalArgumentException::class) fun nonfiniteDeflectRejected() { PointingStickMotion().deflect(Float.NaN, 0f) }
    @Test(expected = IllegalArgumentException::class) fun infiniteDeflectRejected() { PointingStickMotion().deflect(Float.POSITIVE_INFINITY, 0f) }
}
