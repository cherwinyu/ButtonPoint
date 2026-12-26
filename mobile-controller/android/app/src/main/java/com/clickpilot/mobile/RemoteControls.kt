package com.clickpilot.mobile

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.clickpilot.mobile.skin.drawSkin
import com.clickpilot.mobile.skin.skinStateImage
import com.clickpilot.mobile.skin.stateName
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

@Composable
fun DirectionPad(ready: Boolean, client: BluetoothClient, onArrow: (String) -> Unit, modifier: Modifier = Modifier) {
    DirectionRing(ready, onArrow, modifier) {
        StickSurface(ready, client, Modifier.size(56.dp))
    }
}

@Composable
private fun StickSurface(ready: Boolean, client: BluetoothClient, modifier: Modifier) {
    var capOffset by remember { mutableStateOf(Offset.Zero) }
    var capPressed by remember { mutableStateOf(false) }
    val cap = skinStateImage("direction/stick-cap", stateName(disabled = !ready, pressed = capPressed))
    val description = androidx.compose.ui.res.stringResource(R.string.stick_description)
    Canvas(modifier
        .semantics {
            contentDescription = description
            if (!ready) disabled()
        }
        .pointerInput(ready, client) {
            if (!ready) return@pointerInput
            coroutineScope {
                val ticks = this
                awaitEachGesture {
                    val down = awaitFirstDown()
                    if (!PointingStickMotion.contains(down.position.x, down.position.y, size.width, size.height)) return@awaitEachGesture
                    val gesture = client.beginStickMotion() ?: return@awaitEachGesture
                    var sampler: Job? = null
                    try {
                        down.consume()
                        capPressed = true
                        val velocity = PointingStickMotion()
                        while (true) {
                            val point = awaitPointerEvent().changes.firstOrNull { it.id == down.id } ?: break
                            if (!point.pressed || point.isConsumed) break
                            val displacement = (point.position - down.position) / density
                            point.consume()
                            if (velocity.deflect(displacement.x, displacement.y)) {
                                val distance = displacement.getDistance()
                                capOffset = displacement / distance * PointingStickMotion.fraction(distance)
                                if (sampler == null) {
                                    val deflectedAt = point.uptimeMillis * 1_000_000
                                    sampler = ticks.launch {
                                        var previous = deflectedAt
                                        while (isActive) {
                                            val now = withFrameNanos { it }
                                            val (dx, dy) = velocity.step(now - previous)
                                            previous = now
                                            if (dx != 0 || dy != 0) client.stickMove(gesture, dx, dy)
                                        }
                                    }
                                }
                            } else {
                                sampler?.cancel()
                                sampler = null
                                capOffset = Offset.Zero
                                client.recenterStickMotion(gesture)
                            }
                        }
                    } finally {
                        sampler?.cancel()
                        client.endStickMotion(gesture)
                        capOffset = Offset.Zero
                        capPressed = false
                    }
                }
            }
        }) {
        val radius = 16.dp.toPx()
        val capCenter = center + capOffset * (size.minDimension * .16f)
        val halfCanvas = 18.dp.toPx()
        val capSize = Size(2 * halfCanvas, 2 * halfCanvas)
        if (cap == null || !drawSkin(cap, capCenter - Offset(halfCanvas, halfCanvas), capSize)) {
            drawCircle(Color(0xFFD92D20), radius, capCenter)
            drawCircle(Color.White, radius, capCenter, style = Stroke(1.5.dp.toPx()))
        }
    }
}
