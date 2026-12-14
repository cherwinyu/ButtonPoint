package com.clickpilot.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class DirectionRingTest {
    @Test
    fun fourSectorsSendKeyboardDirections() {
        assertEquals("keyboard.arrow.up", target(0f, -90f)?.action)
        assertEquals("keyboard.arrow.left", target(-92f, 8f)?.action)
        assertEquals("keyboard.arrow.right", target(91f, -8f)?.action)
        assertEquals("keyboard.arrow.down", target(7f, 89f)?.action)
    }

    @Test
    fun centerSeamsAndOutsideNeverSendArrowKeys() {
        assertNull(target(0f, 0f))
        assertNull(target(0f, 47f))
        assertNull(target(70f, 71f))
        assertNull(target(-70f, 70f))
        assertNull(target(130f, 130f))
    }

    private fun target(x: Float, y: Float) = ringDirectionAt(x, y, 148f, 48f, 2f)
}
