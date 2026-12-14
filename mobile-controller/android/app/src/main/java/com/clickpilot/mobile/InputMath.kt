package com.clickpilot.mobile

/** Orders samples of one unchanged contact before converting absolute positions to deltas. */
internal class TouchpadSampleCursor(startTime: Long, startX: Float, startY: Float) {
    private var lastTime = startTime
    private var lastX = startX
    private var lastY = startY

    fun accept(time: Long, x: Float, y: Float, historical: Boolean = false): Pair<Float, Float>? {
        if (time < lastTime || (historical && time == lastTime)) return null
        val dx = x - lastX
        val dy = y - lastY
        lastTime = time
        lastX = x
        lastY = y
        return if (dx == 0f && dy == 0f) null else dx to dy
    }
}

/** One gesture owns its residual, never shared with another page or target. */
class MotionAccumulator(private val keepWholeDelta: Boolean = false) {
    private var x = 0f
    private var y = 0f
    private var previousCount = 1
    fun step(dx: Float, dy: Float, fingers: Int, contactsChanged: Boolean = false): Pair<Int, Int> {
        require(dx.isFinite() && dy.isFinite() && fingers in 1..10)
        if (contactsChanged || fingers != previousCount) { x = 0f; y = 0f }
        previousCount = fingers
        // A press or lift spans two contact sets. The next stable frame owns its full delta.
        if (contactsChanged) return 0 to 0
        x += if (fingers >= 2) dx / 8 else dx
        y += if (fingers >= 2) dy / 8 else dy
        if (keepWholeDelta) {
            val outX = x.toInt()
            val outY = y.toInt()
            x -= outX
            y -= outY
            return outX to outY
        }
        val limit = if (fingers >= 2) 8 else 128
        val outX = x.toInt().coerceIn(-limit, limit)
        val outY = y.toInt().coerceIn(-limit, limit)
        // Large outliers are bounded and dropped, not replayed as later movement.
        x = if (kotlin.math.abs(x) > limit) 0f else x - outX
        y = if (kotlin.math.abs(y) > limit) 0f else y - outY
        return outX to outY
    }
}

/** Takes a displacement from this gesture's neutral point in dp. Speed is in desktop pixels/second. */
internal class PointingStickMotion {
    private var residual = MotionAccumulator()
    private var velocityX = 0f
    private var velocityY = 0f

    companion object {
        const val DEAD_ZONE_DP = 4f
        const val FULL_SPEED_DP = 32f
        fun fraction(distance: Float) = ((distance - DEAD_ZONE_DP) / (FULL_SPEED_DP - DEAD_ZONE_DP)).coerceIn(0f, 1f)
        fun contains(x: Float, y: Float, width: Int, height: Int) =
            kotlin.math.hypot(x - width / 2f, y - height / 2f) <= minOf(width, height) / 2f
    }

    fun deflect(dx: Float, dy: Float): Boolean {
        require(dx.isFinite() && dy.isFinite())
        val distance = kotlin.math.hypot(dx, dy)
        if (distance <= DEAD_ZONE_DP) {
            if (velocityX != 0f || velocityY != 0f) residual = MotionAccumulator()
            velocityX = 0f
            velocityY = 0f
            return false
        }
        val fraction = fraction(distance)
        val speed = 1200f * fraction * fraction
        velocityX = dx / distance * speed
        velocityY = dy / distance * speed
        return true
    }

    fun step(elapsedNanos: Long): Pair<Int, Int> {
        val seconds = elapsedNanos.coerceIn(0L, 40_000_000L) / 1_000_000_000f
        return residual.step(velocityX * seconds, velocityY * seconds, 1)
    }
}

fun pcm16LittleEndian(samples: ShortArray, count: Int): ByteArray {
    require(count in 0..samples.size && count <= 960)
    return ByteArray(count * 2).also { bytes ->
        for (i in 0 until count) {
            bytes[i * 2] = (samples[i].toInt() and 255).toByte()
            bytes[i * 2 + 1] = (samples[i].toInt() ushr 8).toByte()
        }
    }
}
