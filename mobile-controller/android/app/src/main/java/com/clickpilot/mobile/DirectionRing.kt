package com.clickpilot.mobile

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.clickpilot.mobile.skin.SkinColor
import com.clickpilot.mobile.skin.drawSkin
import com.clickpilot.mobile.skin.skinColor
import com.clickpilot.mobile.skin.skinImage
import com.clickpilot.mobile.skin.skinStateImage
import kotlin.math.abs

internal enum class RingDirection(
    val action: String,
    val label: Int,
    val angle: Float,
    val x: Float,
    val y: Float,
) {
    Up("keyboard.arrow.up", R.string.arrow_up, -90f, 0f, -1f),
    Left("keyboard.arrow.left", R.string.arrow_left, 180f, -1f, 0f),
    Right("keyboard.arrow.right", R.string.arrow_right, 0f, 1f, 0f),
    Down("keyboard.arrow.down", R.string.arrow_down, 90f, 0f, 1f),
}

internal fun ringDirectionAt(
    x: Float,
    y: Float,
    radius: Float,
    wellRadius: Float,
    separator: Float,
): RingDirection? {
    val squared = x * x + y * y
    if (squared <= wellRadius * wellRadius || squared > radius * radius) return null
    val horizontal = abs(x)
    val vertical = abs(y)
    // Leave a neutral gap at each diagonal, just like the visible seams.
    if (abs(horizontal - vertical) <= separator) return null
    return if (vertical > horizontal) {
        if (y < 0f) RingDirection.Up else RingDirection.Down
    } else {
        if (x < 0f) RingDirection.Left else RingDirection.Right
    }
}

@Composable
internal fun DirectionRing(
    enabled: Boolean,
    onArrow: (String) -> Unit,
    modifier: Modifier = Modifier,
    stick: @Composable BoxScope.() -> Unit,
) {
    val palette = MaterialTheme.colorScheme
    val baseImage = skinStateImage("direction/ring", if (enabled) "normal" else "disabled")
    val pressedImage = skinImage("direction/ring-pressed")
    val wellImage = skinImage("direction/well")
    val arrows = listOf(
        skinImage("direction/arrow-up"),
        skinImage("direction/arrow-left"),
        skinImage("direction/arrow-right"),
        skinImage("direction/arrow-down"),
    )
    val focusInk = skinColor(SkinColor.Focus, palette.primary)
    val send by rememberUpdatedState(onArrow)
    var pressed by remember { mutableStateOf<RingDirection?>(null) }
    var focused by remember { mutableStateOf<RingDirection?>(null) }
    BoxWithConstraints(modifier, contentAlignment = Alignment.Center) {
        val side = minOf(maxWidth, maxHeight, 296.dp)
        val wellDiameter = (side * .335f).coerceIn(76.dp, 96.dp)
        val arrowDistance = side * .33f
        Box(
            Modifier.size(side).pointerInput(enabled, wellDiameter) {
                if (!enabled) return@pointerInput
                fun sector(point: Offset) = ringDirectionAt(
                    point.x - size.width / 2f, point.y - size.height / 2f,
                    minOf(size.width, size.height) / 2f, wellDiameter.toPx() / 2f, 2.dp.toPx()
                )
                awaitEachGesture {
                    val down = awaitFirstDown()
                    // A gesture from the center is handled only by the stick child.
                    val direction = sector(down.position) ?: return@awaitEachGesture
                    down.consume()
                    pressed = direction
                    try {
                        while (true) {
                            val touch = awaitPointerEvent().changes.firstOrNull { it.id == down.id } ?: break
                            if (touch.isConsumed || sector(touch.position) != direction) break
                            touch.consume()
                            if (!touch.pressed) {
                                send(direction.action)
                                break
                            }
                        }
                    } finally {
                        pressed = null
                    }
                }
            },
            contentAlignment = Alignment.Center,
        ) {
            Canvas(Modifier.matchParentSize()) {
                val line = 1.dp.toPx()
                val rim = size.minDimension / 2f
                val well = wellDiameter.toPx() / 2f
                val contrast = if (enabled) palette.onSurface else palette.onSurfaceVariant.copy(alpha = .72f)
                drawCircle(if (enabled) palette.onBackground else palette.outlineVariant)
                val arcBounds = Size(size.width - 2 * line, size.height - 2 * line)
                if (arcBounds.width > 0 && arcBounds.height > 0) {
                    val bounds = Rect(Offset(line, line), arcBounds)
                    for (direction in RingDirection.entries) {
                        val active = enabled && (pressed == direction || focused == direction)
                        val start = direction.angle - 44.5f
                        drawArc(
                            color = if (active) palette.onSurface else palette.surface,
                            startAngle = start,
                            sweepAngle = 89f,
                            useCenter = true,
                            topLeft = bounds.topLeft,
                            size = arcBounds,
                        )
                        val picture = if (enabled && pressed == direction) pressedImage ?: baseImage else baseImage
                        if (picture != null) {
                            val sector = Path().apply {
                                moveTo(center.x, center.y)
                                arcTo(bounds, start, 89f, forceMoveTo = false)
                                close()
                            }
                            clipPath(sector) { drawSkin(picture) }
                        }
                        if (baseImage != null && enabled && pressed == direction && pressedImage == null) {
                            drawArc(palette.onSurface.copy(alpha = .30f), start, 89f, true, bounds.topLeft, arcBounds)
                        }
                        if (baseImage != null && focused == direction) {
                            drawArc(palette.surface, start, 89f, false, bounds.topLeft, arcBounds, style = Stroke(4.dp.toPx()))
                            drawArc(focusInk, start, 89f, false, bounds.topLeft, arcBounds, style = Stroke(2.dp.toPx()))
                        }

                        val anchor = center + Offset(direction.x, direction.y) * arrowDistance.toPx()
                        val along = Offset(direction.x, direction.y)
                        val across = Offset(-direction.y, direction.x)
                        val image = arrows[direction.ordinal]
                        val arrowSide = 24.dp.toPx()
                        val onTexture = picture != null
                        if (onTexture || image != null) {
                            drawCircle(palette.surface, radius = arrowSide / 2f + line, center = anchor)
                        }
                        val painted = image != null && drawSkin(
                            image, anchor - Offset(arrowSide / 2f, arrowSide / 2f), Size(arrowSide, arrowSide),
                        )
                        if (!painted) {
                            val tip = anchor + along * 10.dp.toPx()
                            val shoulders = tip - along * 8.dp.toPx()
                            val ink = if (active && !onTexture) palette.surface else contrast
                            val stroke = 3.5.dp.toPx()
                            val tail = anchor - along * 10.dp.toPx()
                            val left = shoulders + across * 7.dp.toPx()
                            val right = shoulders - across * 7.dp.toPx()
                            val arrow = Path().apply {
                                moveTo(tail.x, tail.y)
                                lineTo(tip.x, tip.y)
                                moveTo(left.x, left.y)
                                lineTo(tip.x, tip.y)
                                lineTo(right.x, right.y)
                            }
                            drawPath(arrow, ink, style = Stroke(stroke, cap = StrokeCap.Round, join = StrokeJoin.Round))
                        }
                    }
                }
                val wellRadius = well.coerceAtMost(rim)
                drawCircle(palette.surfaceVariant, radius = wellRadius)
                if (wellImage != null && wellRadius > 0f) {
                    val diameter = wellRadius * 2
                    val bounds = Rect(center - Offset(wellRadius, wellRadius), Size(diameter, diameter))
                    clipPath(Path().apply { addOval(bounds) }) {
                        drawSkin(wellImage, bounds.topLeft, bounds.size)
                    }
                }
                drawCircle(palette.outlineVariant, radius = wellRadius, style = Stroke(line))
            }
            for (direction in RingDirection.entries) {
                val label = androidx.compose.ui.res.stringResource(direction.label)
                Box(
                    Modifier.offset(arrowDistance * direction.x, arrowDistance * direction.y).size(48.dp)
                        .semantics {
                            role = Role.Button
                            contentDescription = label
                            if (enabled) onClick {
                                send(direction.action)
                                true
                            } else disabled()
                        }
                        .onFocusChanged {
                            if (it.isFocused) focused = direction else if (focused == direction) focused = null
                        }
                        .onKeyEvent { key ->
                            val selects = key.key == Key.Enter || key.key == Key.DirectionCenter || key.key == Key.Spacebar
                            if (enabled && selects && key.type == KeyEventType.KeyUp) send(direction.action)
                            enabled && selects
                        }
                        .focusable(enabled)
                )
            }
            stick()
        }
    }
}
