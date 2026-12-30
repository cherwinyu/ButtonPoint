package com.clickpilot.mobile

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.clickpilot.mobile.skin.*

internal val DockBackground = Color(0xFF161616)
internal val DockInk = Color(0xFFECEBE7)
internal val DockMuted = Color(0xFFB8B8B5)
internal val DockOutline = Color(0xFF6E6E6B)
internal val EmergencyStop = Color(0xFFB5251D)
private val DarkInk = Color(0xFF121212)

@Composable
internal fun dockBackground() = skinColor(SkinColor.Dock, DockBackground)

@Composable
internal fun dockInk() = skinColor(SkinColor.DockText, DockInk)

@Composable
internal fun dockMuted() = skinColor(SkinColor.DockMuted, DockMuted)

@Composable
internal fun dockOutline() = skinColor(SkinColor.Line, DockOutline)

@Composable
internal fun remoteConnectedColor(background: Color = MaterialTheme.colorScheme.background): Color {
    val bright = Color(0xFF4ADE80)
    val dim = Color(0xFF166534)
    val dark = LocalSkinAssets.current?.dark ?: LocalSkinDark.current ?: isSystemInDarkTheme()
    if (LocalSkinAssets.current?.palette == null) return if (dark) bright else dim
    fun contrast(color: Color): Float {
        val a = color.luminance()
        val b = background.luminance()
        return (maxOf(a, b) + .05f) / (minOf(a, b) + .05f)
    }
    return listOf(if (dark) bright else dim, if (dark) dim else bright).firstOrNull { contrast(it) >= 4.5f }
        ?: MaterialTheme.colorScheme.onSurface
}

private val LightRemote = lightColorScheme(
    primary = DarkInk,
    onPrimary = Color.White,
    background = Color(0xFFF3F2EE),
    onBackground = DarkInk,
    surface = Color.White,
    onSurface = DarkInk,
    surfaceVariant = Color(0xFFE6E4DE),
    onSurfaceVariant = Color(0xFF5A5A5A),
    surfaceContainerHigh = Color(0xFFEBE9E4),
    outline = Color(0xFFC4C2BC),
    outlineVariant = Color(0xFFD6D4CE),
    error = Color(0xFFB5251D),
)

private val DarkRemote = darkColorScheme(
    primary = Color(0xFFF4F4F2),
    onPrimary = DarkInk,
    background = DarkInk,
    onBackground = Color(0xFFF4F4F2),
    surface = Color(0xFF1C1C1C),
    onSurface = Color(0xFFF4F4F2),
    surfaceVariant = Color(0xFF2A2A2A),
    onSurfaceVariant = Color(0xFFC8C8C4),
    surfaceContainerHigh = Color(0xFF272727),
    outline = Color(0xFF545454),
    outlineVariant = Color(0xFF363636),
    error = Color(0xFFFF938B),
)

@Composable
internal fun RemoteTheme(content: @Composable () -> Unit) {
    val assets = LocalSkinAssets.current
    val dark = assets?.dark ?: LocalSkinDark.current ?: isSystemInDarkTheme()
    val base = if (dark) DarkRemote else LightRemote
    val colors = assets?.palette?.map { Color(it) }
    fun value(role: SkinColor) = requireNotNull(colors)[role.ordinal]
    val scheme = if (colors == null) base else base.copy(
        background = value(SkinColor.Background), onBackground = value(SkinColor.TextPrimary),
        surface = value(SkinColor.Surface), onSurface = value(SkinColor.TextPrimary),
        surfaceVariant = value(SkinColor.SurfaceMuted), onSurfaceVariant = value(SkinColor.TextSecondary),
        surfaceContainerHigh = value(SkinColor.SurfaceMuted), surfaceContainer = value(SkinColor.Surface),
        primary = value(SkinColor.Accent), onPrimary = value(SkinColor.AccentText),
        outline = value(SkinColor.Line), outlineVariant = value(SkinColor.Line),
    )
    MaterialTheme(colorScheme = scheme, content = content)
}

@Composable
internal fun RemotePointerLayout(
    viewportHeight: Dp,
    minimumSurface: Dp,
    horizontalPadding: Dp,
    surfaceFirst: Boolean,
    modifier: Modifier = Modifier,
    shortcuts: (@Composable () -> Unit)?,
    surface: @Composable (Modifier) -> Unit,
) {
    // Use smaller gaps before forcing the shortcut row below the fold.
    val snug = surfaceFirst && shortcuts != null && viewportHeight < minimumSurface + 48.dp + 36.dp
    val padding = if (snug) 4.dp else 12.dp
    val gap = when {
        shortcuts == null -> 0.dp
        snug -> 6.dp
        else -> 12.dp
    }
    Layout(
        content = {
            Box { shortcuts?.invoke() }
            Box { surface(Modifier.fillMaxSize()) }
        },
        modifier = modifier.verticalScroll(rememberScrollState()).padding(horizontal = horizontalPadding, vertical = padding),
    ) { measurables, constraints ->
        val spacing = gap.roundToPx()
        val toolbar = measurables[0].measure(constraints.copy(minHeight = 0))
        val remaining = viewportHeight.roundToPx() - 2 * padding.roundToPx() - toolbar.height - spacing
        val surfaceHeight = maxOf(remaining, minimumSurface.roundToPx())
        val controls = measurables[1].measure(Constraints.fixed(constraints.maxWidth, surfaceHeight))
        layout(constraints.maxWidth, toolbar.height + controls.height + spacing) {
            controls.placeRelative(0, if (surfaceFirst) 0 else toolbar.height + spacing)
            toolbar.placeRelative(0, if (surfaceFirst) controls.height + spacing else 0)
        }
    }
}

@Composable
internal fun RemoteShortcut(
    label: String,
    icon: RemoteIcon?,
    enabled: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    displayLabel: String = label,
    iconOnly: Boolean = false,
) {
    val palette = MaterialTheme.colorScheme
    val ink = if (enabled) palette.onSurface else palette.onSurfaceVariant
    val shape = RoundedCornerShape(9.dp)
    SkinOutlinedButton(
        onClick = onClick,
        modifier = modifier.heightIn(min = 48.dp).background(palette.surface, shape),
        enabled = enabled,
        shape = shape,
        ink = palette.onSurface,
        disabledInk = palette.onSurfaceVariant,
        border = BorderStroke(1.dp, palette.outlineVariant),
        contentPadding = PaddingValues(horizontal = 5.dp, vertical = 4.dp),
        slot = "controls/key",
    ) {
        if (iconOnly && icon != null) {
            Box(Modifier.clearAndSetSemantics { contentDescription = label }) { RemoteGlyph(icon, ink, 28.dp) }
        } else Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
            if (icon != null && LocalDensity.current.fontScale < 1.3f) RemoteGlyph(icon, ink, 14.dp)
            Text(
                displayLabel,
                modifier = if (displayLabel == label) Modifier
                    else Modifier.clearAndSetSemantics { contentDescription = label },
                style = MaterialTheme.typography.labelMedium,
                textAlign = TextAlign.Center,
            )
        }
    }
}

@Composable
internal fun RemoteKey(
    label: String,
    enabled: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    minimumHeight: Dp = 52.dp,
    shortcut: String? = null,
    smallLabel: Boolean = false,
) {
    val palette = MaterialTheme.colorScheme
    val interactions = remember { MutableInteractionSource() }
    val pressed by interactions.collectIsPressedAsState()
    val focused by interactions.collectIsFocusedAsState()
    val image = skinStateImage("controls/key", stateName(disabled = !enabled, pressed = pressed))
    val shape = RoundedCornerShape(12.dp)
    val focus = skinColor(SkinColor.Focus, palette.primary)
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.heightIn(min = minimumHeight.coerceAtLeast(48.dp)),
        color = palette.surfaceVariant,
        contentColor = if (enabled) palette.onSurface else palette.onSurfaceVariant,
        shape = shape,
        interactionSource = interactions,
        border = if (image != null && focused) BorderStroke(2.dp, focus) else null,
    ) {
        Column(
            Modifier.skinBackground(image).padding(horizontal = 4.dp, vertical = if (smallLabel) 2.dp else 6.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            Text(
                label, Modifier.readable(image != null, palette.surfaceVariant),
                style = if (smallLabel) MaterialTheme.typography.labelSmall else MaterialTheme.typography.bodyLarge,
                fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center,
            )
            if (shortcut != null) Text(
                shortcut,
                Modifier.readable(image != null, palette.surfaceVariant),
                style = MaterialTheme.typography.bodySmall,
                fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace,
                color = palette.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
        }
    }
}

@Composable
internal fun RemoteDock(content: @Composable ColumnScope.() -> Unit) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        color = dockBackground(),
        contentColor = dockInk(),
        shape = RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp),
    ) {
        Box(Modifier.skinBackground("dock/background").navigationBarsPadding(), contentAlignment = Alignment.Center) {
            Column(
                Modifier.widthIn(max = 560.dp).fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
                content = content,
            )
        }
    }
}

private val remotePages = listOf(
    R.string.directions to RemoteIcon.Direction,
    R.string.touchpad to RemoteIcon.Pad,
    R.string.library to RemoteIcon.Keyboard,
    R.string.devices to RemoteIcon.Link,
)

@Composable
internal fun RemoteNavigation(page: Int, onSelect: (Int) -> Unit) {
    val largeText = LocalDensity.current.fontScale >= 1.5f
    val palette = MaterialTheme.colorScheme
    Box(Modifier.fillMaxWidth().background(palette.background), contentAlignment = Alignment.Center) {
        BoxWithConstraints(Modifier.widthIn(max = 480.dp).fillMaxWidth()) {
            val margin = if (maxWidth < 340.dp) 12.dp else 16.dp
            val tabStyle = if (largeText && maxWidth < 340.dp) MaterialTheme.typography.labelSmall
                else MaterialTheme.typography.labelMedium
            val iconTabs = largeText && maxWidth < 300.dp
            Column(Modifier.fillMaxWidth().padding(horizontal = margin)) {
                Row(
                    Modifier.fillMaxWidth().height(IntrinsicSize.Min).selectableGroup(),
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    remotePages.forEachIndexed { index, (label, icon) ->
                        val fullLabel = stringResource(label)
                        val shortLabel = when (icon) {
                            RemoteIcon.Direction -> R.string.nav_directions
                            RemoteIcon.Pad -> R.string.nav_pad
                            RemoteIcon.Keyboard -> R.string.nav_keys
                            RemoteIcon.Link -> R.string.nav_devices
                            else -> label
                        }
                        val selected = page == index
                        // Keep imported tab artwork working after moving the tab row out of the dock.
                        val image = skinStateImage("dock/tab", if (selected) "selected" else "normal")
                        val customIcon = !largeText && icon.asset?.let { skinImage("icons/$it") } != null
                        val preferred = if (selected) palette.onBackground else palette.onSurfaceVariant
                        val color = if (LocalSkinAssets.current?.palette != null) {
                            readableInk(preferred, palette.background, palette.onBackground)
                        } else preferred
                        Box(
                            Modifier.weight(1f).fillMaxHeight().heightIn(min = 48.dp)
                                .selectable(selected, role = Role.Tab, onClick = { onSelect(index) })
                                .skinBackground(image),
                            contentAlignment = Alignment.Center,
                        ) {
                            Row(
                                Modifier.padding(horizontal = 2.dp, vertical = 4.dp)
                                    .readable(image != null, palette.background),
                                horizontalArrangement = Arrangement.spacedBy(4.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                if (customIcon) RemoteGlyph(icon, color, 14.dp, palette.background)
                                if (iconTabs) Box(Modifier.clearAndSetSemantics { contentDescription = fullLabel }) {
                                    RemoteGlyph(icon, color, 24.dp, palette.background)
                                } else Text(
                                    if (largeText) stringResource(shortLabel) else fullLabel,
                                    modifier = Modifier.clearAndSetSemantics { contentDescription = fullLabel },
                                    color = color,
                                    style = tabStyle,
                                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                    textAlign = TextAlign.Center,
                                )
                            }
                            if (selected) Box(
                                Modifier.align(Alignment.BottomCenter).fillMaxWidth(.7f).height(2.dp)
                                    .background(color, RoundedCornerShape(topStart = 2.dp, topEnd = 2.dp))
                            )
                        }
                    }
                }
                HorizontalDivider()
            }
        }
    }
}

internal enum class RemoteIcon(val asset: String? = null) {
    Direction("nav-direction"), Pad("nav-touchpad"), Keyboard("nav-library"), Link("nav-devices"),
    Mic("mic"), Send("send"), Stop("stop"), Computer("computer"), SwitchApp, Backspace
}

@Composable
internal fun RemoteGlyph(
    icon: RemoteIcon,
    color: Color,
    size: Dp = 18.dp,
    fill: Color = MaterialTheme.colorScheme.surface,
) {
    val image = icon.asset?.let { skinImage("icons/$it") }
    val plate = if (icon == RemoteIcon.Stop) null else glyphPlate(image, fill)
    val strokeColor = if (image == null || icon == RemoteIcon.Stop) color else readableInk(color, fill, Color.Black, 3f)
    Canvas(Modifier.size(size)) {
        if (plate != null && plate != fill) {
            drawRoundRect(plate, cornerRadius = CornerRadius(3.dp.toPx()))
        }
        val drawn = image != null && (plate != null || icon == RemoteIcon.Stop) && drawSkin(image)
        if (drawn && icon != RemoteIcon.Stop) return@Canvas
        val stroke = 1.6.dp.toPx()
        fun point(x: Float, y: Float) = Offset(this.size.width * x / 24, this.size.height * y / 24)
        fun line(x1: Float, y1: Float, x2: Float, y2: Float) =
            drawLine(strokeColor, point(x1, y1), point(x2, y2), stroke, StrokeCap.Round)
        fun outline(x: Float, y: Float, width: Float, height: Float, corner: Float) {
            val edge = point(width, height)
            drawRoundRect(strokeColor, point(x, y), Size(edge.x, edge.y), CornerRadius(point(corner, corner).x), style = Stroke(stroke))
        }
        when (icon) {
            RemoteIcon.Direction -> {
                line(3f, 12f, 21f, 12f); line(12f, 3f, 12f, 21f)
                line(3f, 12f, 6f, 9f); line(3f, 12f, 6f, 15f)
                line(21f, 12f, 18f, 9f); line(21f, 12f, 18f, 15f)
                line(12f, 3f, 9f, 6f); line(12f, 3f, 15f, 6f)
                line(12f, 21f, 9f, 18f); line(12f, 21f, 15f, 18f)
            }
            RemoteIcon.Pad -> {
                outline(3f, 4f, 18f, 16f, 3f)
                line(3f, 16f, 21f, 16f)
            }
            RemoteIcon.Keyboard -> {
                outline(2f, 5f, 20f, 14f, 3f)
                for (x in 6..18 step 4) drawCircle(strokeColor, stroke * .55f, point(x.toFloat(), 10f))
                line(8f, 15f, 16f, 15f)
            }
            RemoteIcon.Link -> {
                outline(2f, 8f, 11f, 8f, 4f)
                outline(11f, 8f, 11f, 8f, 4f)
            }
            RemoteIcon.Mic -> {
                outline(9f, 3f, 6f, 12f, 3f)
                drawArc(strokeColor, 0f, 180f, false, point(5f, 6f),
                    Size(point(14f, 14f).x, point(14f, 14f).y), style = Stroke(stroke))
                line(12f, 20f, 12f, 22f)
            }
            RemoteIcon.Send -> {
                line(5f, 19f, 19f, 5f); line(7f, 5f, 19f, 5f)
                line(19f, 5f, 19f, 17f)
            }
            RemoteIcon.Stop -> {
                if (drawn) {
                    drawRoundRect(EmergencyStop, point(3f, 3f), Size(point(18f, 18f).x, point(18f, 18f).y),
                        CornerRadius(point(4f, 4f).x))
                }
                outline(6f, 6f, 12f, 12f, 2f)
            }
            RemoteIcon.Computer -> {
                outline(3f, 4f, 18f, 13f, 2f)
                line(12f, 17f, 12f, 21f)
                line(8f, 21f, 16f, 21f)
            }
            RemoteIcon.SwitchApp -> {
                outline(3f, 4f, 18f, 16f, 2f)
                line(3f, 9f, 21f, 9f)
                line(9f, 9f, 9f, 20f)
            }
            RemoteIcon.Backspace -> {
                line(3f, 12f, 8f, 6f)
                line(8f, 6f, 21f, 6f)
                line(21f, 6f, 21f, 18f)
                line(21f, 18f, 8f, 18f)
                line(8f, 18f, 3f, 12f)
                line(12f, 9f, 17f, 15f)
                line(17f, 9f, 12f, 15f)
            }
        }
    }
}
