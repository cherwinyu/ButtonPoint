package com.clickpilot.mobile.skin

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AlertDialogDefaults
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Outline
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.graphics.toPixelMap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt

internal val LocalSkinAssets = compositionLocalOf<SkinAssets?> { null }

internal enum class SkinColor {
    Background, Surface, SurfaceMuted, TextPrimary, TextSecondary, Line, Accent, AccentText,
    Dock, DockText, DockMuted, Hover, Field, Selected, Focus, Decoration,
}

@Composable
internal fun skinColor(role: SkinColor, fallback: Color): Color =
    LocalSkinAssets.current?.palette?.getOrNull(role.ordinal)?.let(::Color) ?: fallback

internal class SkinImage(val bitmap: ImageBitmap, val slot: SkinSlot)

@Composable
internal fun skinImage(id: String, fallback: String? = null): SkinImage? {
    val images = LocalSkinAssets.current?.images ?: return null
    val source = images[id]?.takeIf { it.hasVisiblePixels }
        ?: fallback?.let(images::get)?.takeIf { it.hasVisiblePixels }
        ?: return null
    return remember(source) { SkinImage(source.bitmap.asImageBitmap(), source.slot) }
}

internal fun contrast(first: Color, second: Color): Float {
    val a = first.compositeOver(second).luminance()
    val b = second.luminance()
    return (maxOf(a, b) + .05f) / (minOf(a, b) + .05f)
}

internal fun readableInk(preferred: Color, fill: Color, semantic: Color, minimum: Float = 4.5f): Color =
    listOf(preferred, semantic, Color.Black, Color.White).first { contrast(it, fill) >= minimum }

@Composable
internal fun glyphPlate(image: SkinImage?, fill: Color): Color? {
    return remember(image, fill) {
        if (image == null) return@remember null
        val pixels = image.bitmap.toPixelMap()
        val strong = ArrayList<Color>()
        var occupied = 0
        val edge = 24
        for (y in 0 until edge) for (x in 0 until edge) {
            val pixel = pixels[(2 * x + 1) * pixels.width / (2 * edge), (2 * y + 1) * pixels.height / (2 * edge)]
            if (pixel.alpha >= .90f) strong += pixel
            if (pixel.alpha >= .50f) occupied++
        }
        if (strong.size < 18 || occupied > edge * edge * .80f) return@remember null
        listOf(fill, Color.White, Color.Black).firstOrNull { plate ->
            strong.count { contrast(it, plate) >= 3f } >= strong.size * .8f
        }
    }
}

internal fun stateName(
    disabled: Boolean = false,
    pressed: Boolean = false,
    selected: Boolean = false,
    hovered: Boolean = false,
): String = when {
    disabled -> "disabled"
    pressed -> "pressed"
    selected -> "selected"
    hovered -> "hover"
    else -> "normal"
}

@Composable
internal fun skinStateImage(base: String, state: String, defaultState: String = "normal"): SkinImage? =
    skinImage("$base-$state", "$base-$defaultState")

internal fun Modifier.skinBackground(image: SkinImage?, shape: Shape? = null): Modifier =
    if (image == null) this else drawBehind {
        when (val outline = shape?.createOutline(size, layoutDirection, this)) {
            null, is Outline.Rectangle -> drawSkin(image)
            is Outline.Rounded -> clipPath(Path().apply { addRoundRect(outline.roundRect) }) { drawSkin(image) }
            is Outline.Generic -> clipPath(outline.path) { drawSkin(image) }
        }
    }

@Composable
internal fun Modifier.skinBackground(slot: String): Modifier = skinBackground(skinImage(slot))

// Keep author textures out of the immediate text region. This is applied only when an
// enclosing background image is present. Text, focus, and state still come from Compose.
internal fun Modifier.readable(onImage: Boolean, color: Color): Modifier =
    if (onImage) background(color, RoundedCornerShape(4.dp)).then(
        Modifier.drawBehind {
            val padding = 2.dp.toPx()
            drawRoundRect(
                color,
                topLeft = Offset(-padding, -padding),
                size = Size(size.width + 2 * padding, size.height + 2 * padding),
                cornerRadius = androidx.compose.ui.geometry.CornerRadius(4.dp.toPx()),
            )
        }
    ) else this

internal fun nineSliceStops(total: Int, start: Int, end: Int): IntArray? =
    if (total <= 0 || start < 0 || end < 0 || start + end >= total) null
    else intArrayOf(0, start, total - end, total)

internal fun DrawScope.drawSkin(
    image: SkinImage,
    topLeft: Offset = Offset.Zero,
    extent: Size = size,
): Boolean {
    val source = image.bitmap
    val slot = image.slot
    val width = extent.width.roundToInt()
    val height = extent.height.roundToInt()
    val x = topLeft.x.roundToInt()
    val y = topLeft.y.roundToInt()
    if (width <= 0 || height <= 0) return false
    if (width < slot.minimumSize[0].dp.roundToPx() || height < slot.minimumSize[1].dp.roundToPx()) return false

    fun part(sx: Int, sy: Int, sw: Int, sh: Int, dx: Int, dy: Int, dw: Int, dh: Int) {
        if (sw > 0 && sh > 0 && dw > 0 && dh > 0) drawImage(
            source, IntOffset(sx, sy), IntSize(sw, sh),
            IntOffset(dx, dy), IntSize(dw, dh), filterQuality = FilterQuality.Medium,
        )
    }
    return when (slot.scaleMode) {
        "nine" -> {
            val s = slot.sourceSlice
            val d = slot.capInsets.map { it.dp.roundToPx() }
            val sx = nineSliceStops(source.width, s[0], s[2]) ?: return false
            val sy = nineSliceStops(source.height, s[1], s[3]) ?: return false
            val dx = nineSliceStops(width, d[0], d[2]) ?: return false
            val dy = nineSliceStops(height, d[1], d[3]) ?: return false
            for (row in 0..2) for (col in 0..2) part(
                sx[col], sy[row], sx[col + 1] - sx[col], sy[row + 1] - sy[row],
                x + dx[col], y + dy[row], dx[col + 1] - dx[col], dy[row + 1] - dy[row],
            )
            true
        }
        "fit" -> {
            val scale = minOf(width.toFloat() / source.width, height.toFloat() / source.height)
            val dw = (source.width * scale).roundToInt()
            val dh = (source.height * scale).roundToInt()
            part(0, 0, source.width, source.height, x + (width - dw) / 2, y + (height - dh) / 2, dw, dh)
            true
        }
        "crop" -> {
            val scale = maxOf(width.toFloat() / source.width, height.toFloat() / source.height)
            val sw = (width / scale).roundToInt().coerceIn(1, source.width)
            val sh = (height / scale).roundToInt().coerceIn(1, source.height)
            part((source.width - sw) / 2, (source.height - sh) / 2, sw, sh, x, y, width, height)
            true
        }
        "stretch" -> {
            part(0, 0, source.width, source.height, x, y, width, height)
            true
        }
        else -> false
    }
}

@Composable
internal fun SkinLayer(image: SkinImage?, modifier: Modifier) {
    if (image != null) Canvas(modifier) { drawSkin(image) }
}

private enum class ButtonKind { Filled, Outline, Text }

@Composable
private fun SkinButton(
    kind: ButtonKind,
    onClick: () -> Unit,
    modifier: Modifier,
    enabled: Boolean,
    shape: Shape,
    padding: PaddingValues,
    slot: String,
    fill: Color,
    ink: Color,
    disabledInk: Color,
    border: BorderStroke?,
    content: @Composable RowScope.() -> Unit,
) {
    val interactions = remember { MutableInteractionSource() }
    val pressed by interactions.collectIsPressedAsState()
    val focused by interactions.collectIsFocusedAsState()
    val image = skinStateImage(slot, stateName(disabled = !enabled, pressed = pressed))
    val focus = skinColor(SkinColor.Focus, MaterialTheme.colorScheme.primary)
    val themed = image != null
    val custom = LocalSkinAssets.current?.palette != null || themed
    val palette = MaterialTheme.colorScheme
    val foreground = if (custom) readableInk(ink, fill, palette.onSurface) else ink
    val styled = if (themed) {
        modifier.background(fill, shape).skinBackground(image, shape)
            .then(if (focused) Modifier.border(2.dp, focus, shape) else Modifier)
            .then(if (slot == "dock/stop") Modifier.border(2.dp, fill, shape) else Modifier)
    } else modifier
    val colors = ButtonDefaults.buttonColors(
        containerColor = if (themed) Color.Transparent else if (kind == ButtonKind.Filled) fill else Color.Transparent,
        contentColor = foreground,
        disabledContainerColor = if (themed || kind != ButtonKind.Filled) Color.Transparent
            else MaterialTheme.colorScheme.onSurface.copy(alpha = .12f),
        disabledContentColor = disabledInk,
    )
    val label: @Composable RowScope.() -> Unit = {
        if (themed || custom && kind != ButtonKind.Filled) Box(
            modifier = Modifier.readable(true, fill),
            contentAlignment = Alignment.Center,
        ) {
            androidx.compose.foundation.layout.Row(content = content, verticalAlignment = Alignment.CenterVertically)
        } else content()
    }
    when (kind) {
        ButtonKind.Filled -> Button(onClick, styled, enabled, shape, colors, border = border,
            contentPadding = padding, interactionSource = interactions, content = label)
        ButtonKind.Outline -> OutlinedButton(onClick, styled, enabled, shape, colors, border = border,
            contentPadding = padding, interactionSource = interactions, content = label)
        ButtonKind.Text -> TextButton(onClick, styled, enabled, shape, colors,
            contentPadding = padding, interactionSource = interactions, content = label)
    }
}

@Composable
internal fun SkinOutlinedButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    shape: Shape = ButtonDefaults.outlinedShape,
    fill: Color = MaterialTheme.colorScheme.surface,
    ink: Color = MaterialTheme.colorScheme.primary,
    disabledInk: Color = MaterialTheme.colorScheme.onSurface.copy(alpha = .38f),
    border: BorderStroke = ButtonDefaults.outlinedButtonBorder(enabled),
    contentPadding: PaddingValues = ButtonDefaults.ContentPadding,
    slot: String = "controls/button",
    content: @Composable RowScope.() -> Unit,
) = SkinButton(ButtonKind.Outline, onClick, modifier, enabled, shape, contentPadding, slot, fill, ink, disabledInk, border, content)

@Composable
internal fun SkinFilledButton(
    onClick: () -> Unit,
    modifier: Modifier,
    shape: Shape,
    fill: Color,
    ink: Color,
    contentPadding: PaddingValues,
    slot: String,
    enabled: Boolean = true,
    content: @Composable RowScope.() -> Unit,
) = SkinButton(ButtonKind.Filled, onClick, modifier, enabled, shape, contentPadding, slot, fill, ink, ink, null, content)

@Composable
internal fun SkinTextButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    content: @Composable RowScope.() -> Unit,
) = SkinButton(
    ButtonKind.Text, onClick, modifier, enabled, ButtonDefaults.textShape, ButtonDefaults.TextButtonContentPadding,
    "controls/button", MaterialTheme.colorScheme.surface, MaterialTheme.colorScheme.primary,
    MaterialTheme.colorScheme.onSurface.copy(alpha = .38f), null, content,
)

@Composable
internal fun SkinDialog(
    onDismissRequest: () -> Unit,
    title: @Composable () -> Unit,
    text: @Composable () -> Unit,
    confirmButton: @Composable () -> Unit,
    dismissButton: (@Composable () -> Unit)? = null,
) {
    val artwork = skinImage("surfaces/dialog")
    val fill = AlertDialogDefaults.containerColor
    val shape = AlertDialogDefaults.shape
    AlertDialog(
        onDismissRequest = onDismissRequest,
        confirmButton = confirmButton,
        dismissButton = dismissButton,
        title = {
            if (artwork == null) title()
            else Box(Modifier.readable(true, fill)) {
                val ink = readableInk(LocalContentColor.current, fill, MaterialTheme.colorScheme.onSurface)
                CompositionLocalProvider(LocalContentColor provides ink, content = title)
            }
        },
        text = {
            if (artwork == null) text()
            else Box(Modifier.readable(true, fill)) {
                val ink = readableInk(LocalContentColor.current, fill, MaterialTheme.colorScheme.onSurface)
                CompositionLocalProvider(LocalContentColor provides ink, content = text)
            }
        },
        modifier = if (artwork == null) Modifier
            else Modifier.clip(shape).background(fill).skinBackground(artwork),
        containerColor = if (artwork == null) fill else Color.Transparent,
    )
}

@Composable
internal fun SkinField(
    value: String,
    onValueChange: (String) -> Unit,
    label: @Composable () -> Unit,
    modifier: Modifier = Modifier,
) {
    val interaction = remember { MutableInteractionSource() }
    val focused by interaction.collectIsFocusedAsState()
    val image = skinStateImage("controls/field", if (focused) "focused" else "normal")
    val fill = skinColor(SkinColor.Field, MaterialTheme.colorScheme.surface)
    val focus = skinColor(SkinColor.Focus, MaterialTheme.colorScheme.primary)
    val styled = if (image != null) modifier.drawBehind {
        val top = 9.dp.toPx()
        drawSkin(image, Offset(0f, top), Size(size.width, (size.height - top).coerceAtLeast(0f)))
        val x = 10.dp.toPx()
        if (size.width > 2 * x && size.height > top + x) drawRect(
            fill, Offset(x, top), Size(size.width - 2 * x, size.height - top - x),
        )
    } else modifier
    OutlinedTextField(
        value, onValueChange, styled, label = label, singleLine = true, interactionSource = interaction,
        colors = if (image == null) OutlinedTextFieldDefaults.colors()
        else OutlinedTextFieldDefaults.colors(focusedBorderColor = focus, focusedLabelColor = MaterialTheme.colorScheme.onSurface),
    )
}

@Composable
internal fun SkinRadio(selected: Boolean, enabled: Boolean = true) {
    val image = skinStateImage(
        "controls/radio", if (!enabled) "disabled" else if (selected) "on" else "off", "off",
    )
    val palette = MaterialTheme.colorScheme
    RadioButton(
        selected, onClick = null, enabled = enabled,
        modifier = if (image == null) Modifier else Modifier.drawWithContent {
            drawContent()
            val radius = 10.dp.toPx()
            drawSkin(image, center - Offset(radius, radius), Size(radius * 2, radius * 2))
            drawCircle(palette.onSurface, radius = 9.dp.toPx(), style = Stroke(1.dp.toPx()))
            if (selected) {
                drawCircle(palette.surface, radius = 6.dp.toPx())
                drawCircle(palette.onSurface, radius = 4.dp.toPx())
            }
        },
    )
}

@Composable
internal fun SkinSwitch(checked: Boolean, onCheckedChange: ((Boolean) -> Unit)?, enabled: Boolean = true) {
    val track = skinStateImage(
        "controls/switch-track", if (!enabled) "disabled" else if (checked) "on" else "off", "off",
    )
    val thumb = skinImage(if (enabled) "controls/switch-thumb" else "controls/switch-thumb-disabled", "controls/switch-thumb")
    if (track == null && thumb == null) {
        Switch(checked, onCheckedChange, enabled = enabled)
        return
    }
    val palette = MaterialTheme.colorScheme
    val handleOffset by androidx.compose.animation.core.animateDpAsState(
        if (checked) 10.dp else (-12).dp, label = "switch artwork",
    )
    // Draw over the Material3 control without substituting its pointer, focus, or toggle semantics.
    Switch(
        checked, onCheckedChange, enabled = enabled,
        modifier = Modifier.drawWithContent {
            drawContent()
            val halfWidth = 26.dp.toPx()
            val halfHeight = 16.dp.toPx()
            if (track != null) drawSkin(track, center - Offset(halfWidth, halfHeight), Size(2 * halfWidth, 2 * halfHeight))
            val direction = if (layoutDirection == androidx.compose.ui.unit.LayoutDirection.Rtl) -1 else 1
            val handle = center + Offset(handleOffset.toPx() * direction, 0f)
            val radius = if (checked) 12.dp.toPx() else 8.dp.toPx()
            drawCircle(palette.surface, radius, handle)
            if (thumb != null) drawSkin(thumb, handle - Offset(radius, radius), Size(radius * 2, radius * 2))
            drawCircle(palette.onSurface, radius - 0.5.dp.toPx(), handle, style = Stroke(1.dp.toPx()))
        },
    )
}
