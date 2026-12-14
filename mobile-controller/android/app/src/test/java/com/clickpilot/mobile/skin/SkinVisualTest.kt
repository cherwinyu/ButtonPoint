package com.clickpilot.mobile.skin

import android.app.Activity
import android.content.Intent
import android.content.res.Configuration
import android.net.Uri
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.os.SystemClock
import android.view.InputDevice
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color as ComposeColor
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.dp
import com.clickpilot.mobile.DirectionRing
import com.clickpilot.mobile.DirectionPad
import com.clickpilot.mobile.BluetoothClient
import com.clickpilot.mobile.MainActivity
import com.clickpilot.mobile.R
import com.clickpilot.mobile.RemoteGlyph
import com.clickpilot.mobile.RemoteIcon
import com.clickpilot.mobile.RemoteDock
import com.clickpilot.mobile.RemoteKey
import com.clickpilot.mobile.RemoteNavigation
import com.clickpilot.mobile.RemoteSessionService
import com.clickpilot.mobile.RemoteTheme
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [32], qualifiers = "en-w360dp-h640dp-port-mdpi")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@OptIn(ExperimentalComposeUiApi::class, ExperimentalTestApi::class)
class SkinVisualTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    @Test
    fun changingOnlySystemNightModeKeepsTheActivityThatOwnsGestures() {
        val app = RuntimeEnvironment.getApplication()
        val intent = Intent(app, RemoteSessionService::class.java)
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val rig = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            val activity = rig.get()
            val next = Configuration(activity.resources.configuration)
            val oldMode = next.uiMode and Configuration.UI_MODE_NIGHT_MASK
            val newMode = if (oldMode == Configuration.UI_MODE_NIGHT_YES) {
                Configuration.UI_MODE_NIGHT_NO
            } else {
                Configuration.UI_MODE_NIGHT_YES
            }
            next.uiMode = (next.uiMode and Configuration.UI_MODE_NIGHT_MASK.inv()) or newMode
            rig.configurationChange(next)
            assertSame("System night mode must keep the gesture-owning Activity", activity, rig.get())
            assertEquals(newMode, activity.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK)
        } finally {
            rig.pause().stop().destroy()
            service.destroy()
        }
    }

    @Test
    fun defaultSystemColorsWaitForBusinessInput() {
        val repository = SkinRepository.get(RuntimeEnvironment.getApplication())
        runBlocking {
            repository.start(systemDark = false)
            repository.select(null)
            repository.setThemeMode(SkinThemeMode.SYSTEM)
        }
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val activity = rig.get()
        val held = mutableStateOf(false)
        val night = mutableStateOf(false)
        fun bodyPixel(): Int {
            val image = raster(frame(activity) as View)
            return try { image.getPixel(width / 2, height / 2) } finally { image.recycle() }
        }
        try {
            activity.setContent {
                val configuration = Configuration().apply {
                    uiMode = if (night.value) Configuration.UI_MODE_NIGHT_YES else Configuration.UI_MODE_NIGHT_NO
                }
                CompositionLocalProvider(LocalConfiguration provides configuration) {
                    SkinHost({ held.value }) { _, _, _ ->
                        RemoteTheme {
                            Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background))
                        }
                    }
                }
            }
            assertEquals(Color.rgb(243, 242, 238), bodyPixel())
            compose.runOnIdle { held.value = true }
            compose.runOnIdle { night.value = true }
            assertEquals("Default theme must stay light during business input", Color.rgb(243, 242, 238), bodyPixel())
            compose.runOnIdle { held.value = false }
            assertEquals(Color.rgb(18, 18, 18), bodyPixel())
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun smallerTargetsFallBackAndPixelStopsFollowSourceAndDestinationIndependently() {
        assertArrayEquals(intArrayOf(0, 48, 208, 256), nineSliceStops(256, 48, 48))
        assertArrayEquals(intArrayOf(0, 12, 88, 100), nineSliceStops(100, 12, 12))
        assertArrayEquals(intArrayOf(0, 24, 176, 200), nineSliceStops(200, 24, 24))
        assertNull(nineSliceStops(24, 12, 12))
        assertNull(nineSliceStops(23, 12, 12))
        assertEquals("disabled", stateName(disabled = true, pressed = true, selected = true, hovered = true))
        assertEquals("pressed", stateName(pressed = true, selected = true, hovered = true))
        assertEquals("selected", stateName(selected = true, hovered = true))
    }

    @Test
    fun newestWaitingChangeWinsAndCancelKeepsPreviousAppearance() = runBlocking {
        val session = SkinSession(SkinRepository(RuntimeEnvironment.getApplication()))
        val changes = mutableListOf<String>()
        session.inputActive = true
        session.enqueue { changes += "first" }
        session.enqueue { changes += "newest" }
        session.applyPending()
        assertEquals(emptyList<String>(), changes)
        session.inputActive = false
        session.applyPending()
        assertEquals(listOf("newest"), changes)
        session.enqueue { changes += "canceled" }
        session.cancelWaiting()
        session.applyPending()
        assertEquals(listOf("newest"), changes)
    }

    @Test
    fun documentResultArrivesWhenRemoteContentIsUnmounted() {
        val archive = File(requireNotNull(System.getProperty("clickpilot.skin.fixtures")), "v1-minimal.clickpilotskin")
        val sceneVisible = mutableStateOf(true)
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val activity = rig.get()
        lateinit var session: SkinSession
        lateinit var picks: SkinDocuments
        try {
            activity.setContent {
                SkinHost(otherInputActive = { false }) { current, heldInput, documents ->
                    SideEffect { session = current; picks = documents }
                    if (sceneVisible.value) Box(heldInput.fillMaxSize())
                }
            }
            frame(activity)
            val target = "b7ecfc0e-01ca-4ac2-8209-ad609c043795"
            picks.chooseArchive(target)
            val request = requireNotNull(shadowOf(activity).nextStartedActivityForResult)
            assertEquals(Intent.ACTION_OPEN_DOCUMENT, request.intent.action)
            sceneVisible.value = false
            frame(activity)
            assertTrue(activity.activityResultRegistry.dispatchResult(
                request.requestCode, Activity.RESULT_OK, Intent().setData(Uri.fromFile(archive)),
            ))
            for (attempt in 0 until 90) {
                frame(activity)
                if (!session.inspecting && session.candidate != null) break
                // The repository uses real background IO; advancing Robolectric virtual time
                // alone does not wait for that dispatcher's work.
                Thread.sleep(5)
            }
            val parsed = requireNotNull(session.candidate) { session.lastError?.message ?: "Document result was lost" }
            assertEquals("v1-minimal", parsed.name)
            assertEquals(target, session.updateTarget)
            assertTrue(session.settingsExpanded)
            runBlocking { session.repository.discard(parsed) }
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun documentUpdateRetainsItsTargetAcrossActivityRecreation() {
        val archive = File(requireNotNull(System.getProperty("clickpilot.skin.fixtures")), "v1-minimal.clickpilotskin")
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        lateinit var session: SkinSession
        lateinit var documents: SkinDocuments
        fun mount(activity: ComponentActivity) {
            activity.setContent {
                SkinHost(otherInputActive = { false }) { current, inputModifier, picks ->
                    SideEffect { session = current; documents = picks }
                    Box(inputModifier.fillMaxSize())
                }
            }
            frame(activity)
        }
        try {
            val target = "b7ecfc0e-01ca-4ac2-8209-ad609c043795"
            mount(rig.get())
            documents.chooseArchive(target)
            val request = requireNotNull(shadowOf(rig.get()).nextStartedActivityForResult)
            assertEquals(Intent.ACTION_OPEN_DOCUMENT, request.intent.action)
            val oldSession = session
            rig.recreate()
            mount(rig.get())
            assertTrue("The result must be handled by the recreated host", session !== oldSession)
            assertTrue(rig.get().activityResultRegistry.dispatchResult(
                request.requestCode, Activity.RESULT_OK, Intent().setData(Uri.fromFile(archive)),
            ))
            for (attempt in 0 until 90) {
                frame(rig.get())
                if (!session.inspecting && session.candidate != null) break
                Thread.sleep(5)
            }
            val parsed = requireNotNull(session.candidate) { session.lastError?.message ?: "Document result was lost" }
            assertEquals(target, session.updateTarget)
            assertNull(session.repository.state.value.activeId)
            runBlocking { session.repository.discard(parsed) }
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun appearanceWaitsUntilTheLastFingerIsReleased() {
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val activity = rig.get()
        lateinit var session: SkinSession
        var applies = 0
        try {
            activity.setContent {
                SkinHost(otherInputActive = { false }) { current, inputModifier, _ ->
                    SideEffect { session = current }
                    Box(inputModifier.fillMaxSize().clickable {})
                }
            }
            val surface = frame(activity) as View
            val started = SystemClock.uptimeMillis()
            touch(surface, MotionEvent.ACTION_DOWN, 45f, 90f, started)
            assertTrue(session.inputActive)
            session.enqueue { applies++ }
            frame(activity)
            touchPair(surface, MotionEvent.ACTION_POINTER_DOWN or (1 shl MotionEvent.ACTION_POINTER_INDEX_SHIFT), started)
            touchPair(surface, MotionEvent.ACTION_POINTER_UP, started)
            frame(activity)
            assertTrue(session.inputActive)
            assertEquals(0, applies)
            val release = MotionEvent.obtain(
                started, SystemClock.uptimeMillis(), MotionEvent.ACTION_UP, 1,
                arrayOf(MotionEvent.PointerProperties().apply { id = 1; toolType = MotionEvent.TOOL_TYPE_FINGER }),
                arrayOf(MotionEvent.PointerCoords().apply { x = 70f; y = 100f; pressure = 1f; size = 1f }),
                0, 0, 1f, 1f, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0,
            )
            try {
                surface.dispatchTouchEvent(release)
            } finally {
                release.recycle()
            }
            for (attempt in 0 until 30) {
                frame(activity)
                if (applies == 1) break
                Thread.sleep(4)
            }
            assertTrue(!session.inputActive)
            assertEquals(1, applies)
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun fourDirectionsAndNeutralBandAreIdenticalWithCustomRing() {
        val custom = SkinAssets(
            generation = 1,
            images = listOf(
                solid("direction/ring-normal", normal),
                solid("direction/ring-pressed", pressed),
                solid("direction/well", well),
            ).associateBy { it.slot.id },
        )
        for (edge in listOf(176, 216, 296)) {
            val program = exerciseRing(edge, null)
            val themed = exerciseRing(edge, custom)
            assertEquals(program.first, themed.first)
            assertNotEquals(program.second, themed.second)
        }
    }

    @Test
    fun stopGlyphRetainsProgramShapeOverOpaqueDecoration() {
        val slot = solid("icons/stop", Color.BLACK)
        val assets = SkinAssets(images = mapOf(slot.slot.id to slot))
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        try {
            val activity = rig.get()
            activity.setContent {
                CompositionLocalProvider(LocalSkinAssets provides assets) {
                    RemoteTheme {
                        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                            RemoteGlyph(RemoteIcon.Stop, ComposeColor.White, 24.dp)
                        }
                    }
                }
            }
            val screenshot = raster(frame(activity) as View)
            val x = width / 2
            val y = height / 2
            assertEquals(Color.BLACK, screenshot.getPixel(x - 10, y))
            save(screenshot, "stop-icon-program-overlay")
            val markerPixels = (-7..7).flatMap { dy ->
                (-7..7).map { dx -> screenshot.getPixel(x + dx, y + dy) }
            }
            assertTrue("Program stop stroke is missing", Color.WHITE in markerPixels)
            screenshot.recycle()
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun lowContrastMicKeepsVisibleStrokes() {
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val asset = solid("icons/mic", Color.WHITE)
        try {
            rig.get().setContent {
                CompositionLocalProvider(LocalSkinAssets provides SkinAssets(images = mapOf(asset.slot.id to asset))) {
                    Box(Modifier.fillMaxSize().background(ComposeColor.White), contentAlignment = Alignment.Center) {
                        RemoteGlyph(RemoteIcon.Mic, ComposeColor.Black, 19.dp)
                    }
                }
            }
            val image = raster(frame(rig.get()) as View)
            val darkPixels = (width / 2 - 8 until width / 2 + 8).sumOf { x ->
                (height / 2 - 8 until height / 2 + 8).count { y -> Color.red(image.getPixel(x, y)) < 120 }
            }
            assertTrue("The white microphone artwork erased the visible glyph", darkPixels >= 10)
            save(image, "mobile-mic-contrast")
            image.recycle()
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun validatedSingleIconArchivesRenderOnlyTheIndexedGlyph() {
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val activity = rig.get()
        val contract = SkinContract.load(activity.resources.assets)
        val repository = SkinRepository(activity)
        val icons = RemoteIcon.entries.filter { it.asset != null }
        val selection = mutableStateOf<SkinAssets?>(null)
        val edge = 40
        val marker = Color.rgb(22, 43, 230)
        val scratch = activity.cacheDir
        assertEquals(contract.slots.values.count { it.id.startsWith("icons/") }, icons.size)
        fun glyphBounds(index: Int) = (18 + index % 4 * 73) to (28 + index / 4 * 73)
        try {
            activity.setContent {
                CompositionLocalProvider(LocalSkinAssets provides selection.value) {
                    Box(Modifier.fillMaxSize().background(ComposeColor.White)) {
                        icons.forEachIndexed { index, icon ->
                            val (x, y) = glyphBounds(index)
                            Box(Modifier.offset(x.dp, y.dp)) {
                                RemoteGlyph(icon, ComposeColor.Black, edge.dp, ComposeColor.White)
                            }
                        }
                    }
                }
            }
            val baseline = raster(frame(activity) as View)
            icons.forEachIndexed { index, icon ->
                val slotId = "icons/${icon.asset}"
                val slot = contract.slots.values.single { it.id == slotId }
                val archive = File(scratch, "roi-${icon.asset}.clickpilotskin")
                val picture = Bitmap.createBitmap(slot.sourceSize[0], slot.sourceSize[1], Bitmap.Config.ARGB_8888)
                val paint = android.graphics.Paint().apply { color = marker }
                Canvas(picture).apply {
                    val w = picture.width.toFloat()
                    val h = picture.height.toFloat()
                    drawRect(w / 6, h / 7, w / 3, h * 6 / 7, paint)
                    drawRect(w / 3, h * 4 / 7, w * 5 / 6, h * 6 / 7, paint)
                    if (icon == RemoteIcon.Stop) drawRect(w / 40, h / 6, w / 8, h * 5 / 6, paint)
                }
                ZipOutputStream(archive.outputStream()).use { zip ->
                    zip.putNextEntry(ZipEntry("skin.json").also { it.time = 1577836800000 })
                    zip.write("""{"format":"clickpilot-skin","formatVersion":1,"assetContract":{"android":1},"templateRevision":1}""".toByteArray())
                    zip.closeEntry()
                    zip.putNextEntry(ZipEntry("android/light/${slot.path}").also { it.time = 1577836800000 })
                    check(picture.compress(Bitmap.CompressFormat.PNG, 100, zip))
                    zip.closeEntry()
                }
                picture.recycle()
                val parsed = runBlocking { repository.prepareImport(Uri.fromFile(archive)) }
                val preview = runBlocking { repository.previewCandidate(parsed, dark = false) }
                assertEquals(setOf(slotId), preview.images.keys)
                selection.value = preview
                val after = raster(frame(activity) as View)
                val (x, y) = glyphBounds(index)
                var changed = 0
                var markerPixels = 0
                var retainedInk = 0
                val comparison = Bitmap.createBitmap(edge, edge * 2 + 4, Bitmap.Config.ARGB_8888)
                comparison.eraseColor(Color.WHITE)
                for (dy in 0 until height) for (dx in 0 until width) {
                    val before = baseline.getPixel(dx, dy)
                    val now = after.getPixel(dx, dy)
                    if (dx in x until x + edge && dy in y until y + edge) {
                        if (before != now) changed++
                        if (now == marker) markerPixels++
                        if (dx in x + 9..x + 30 && dy in y + 9..y + 30 &&
                            Color.red(before) < 100 && Color.red(now) < 100) retainedInk++
                        comparison.setPixel(dx - x, dy - y, before)
                        comparison.setPixel(dx - x, dy - y + edge + 4, now)
                    } else if (before != now) {
                        throw AssertionError("$slotId changed pixels outside its glyph at ($dx,$dy)")
                    }
                }
                save(comparison, "android-single-${icon.asset}")
                assertTrue("$slotId changed=$changed, marker=$markerPixels", changed > 60 && markerPixels > 60)
                if (icon == RemoteIcon.Stop) assertTrue("The program stop outline retained $retainedInk pixels", retainedInk > 30)
                val sha = java.security.MessageDigest.getInstance("SHA-256").digest(archive.readBytes())
                    .joinToString("") { "%02x".format(it) }
                println("ANDROID_ICON_ROI $slotId $x $y $edge $changed $markerPixels $sha")
                comparison.recycle()
                after.recycle()
                selection.value = null
                frame(activity)
                preview.images.values.forEach { it.bitmap.recycle() }
                runBlocking { repository.discard(parsed) }
                check(archive.delete())
            }
            baseline.recycle()
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun remainingControlAndDirectionAssetsRenderInsideTheirConsumers() {
        val cases = listOf(
            SlotCase("controls/key-normal", "key"),
            SlotCase("controls/key-pressed", "key", pressed = true),
            SlotCase("controls/key-disabled", "key", enabled = false),
            SlotCase("controls/button-pressed", "button", pressed = true),
            SlotCase("controls/button-disabled", "button", enabled = false),
            SlotCase("controls/field-normal", "field"),
            SlotCase("controls/field-focused", "field", selected = true),
            SlotCase("controls/switch-track-off", "switch"),
            SlotCase("controls/switch-track-on", "switch", selected = true),
            SlotCase("controls/switch-track-disabled", "switch", enabled = false),
            SlotCase("controls/switch-thumb", "switch"),
            SlotCase("controls/switch-thumb-disabled", "switch", enabled = false),
            SlotCase("controls/radio-off", "radio"),
            SlotCase("controls/radio-on", "radio", selected = true),
            SlotCase("controls/radio-disabled", "radio", enabled = false),
            SlotCase("direction/ring-disabled", "ring", enabled = false),
            SlotCase("direction/arrow-up", "ring"),
            SlotCase("direction/arrow-left", "ring"),
            SlotCase("direction/arrow-right", "ring"),
            SlotCase("direction/arrow-down", "ring"),
            SlotCase("direction/stick-cap-normal", "stick"),
            SlotCase("direction/stick-cap-disabled", "stick", enabled = false),
            SlotCase("dock/background", "dock"),
            SlotCase("dock/send-normal", "dock-button"),
            SlotCase("dock/send-pressed", "dock-button", pressed = true),
            SlotCase("dock/send-disabled", "dock-button", enabled = false),
            SlotCase("dock/connect-normal", "dock-button"),
            SlotCase("dock/connect-pressed", "dock-button", pressed = true),
            SlotCase("dock/connect-disabled", "dock-button", enabled = false),
            SlotCase("dock/stop-normal", "stop-button"),
            SlotCase("dock/stop-pressed", "stop-button", pressed = true),
            SlotCase("dock/stop-disabled", "stop-button", enabled = false),
            SlotCase("dock/tab-normal", "tabs"),
            SlotCase("dock/tab-selected", "tabs"),
        )
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val activity = rig.get()
        val slots = SkinContract.load(activity.resources.assets).slots
        val repository = SkinRepository(activity)
        val case = mutableStateOf(cases.first())
        val assets = mutableStateOf<SkinAssets?>(null)
        val disconnected = BluetoothClient(object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: org.json.JSONObject) = Unit
        })
        var actions = 0
        val marker = Color.rgb(255, 0, 170)
        try {
            activity.setContent {
                val sample = case.value
                CompositionLocalProvider(LocalSkinAssets provides assets.value) {
                    RemoteTheme {
                        Box(Modifier.fillMaxSize().background(ComposeColor.White)) {
                            androidx.compose.runtime.key(sample) {
                                Box(Modifier.offset(20.dp, 90.dp).size(320.dp, 240.dp), contentAlignment = Alignment.Center) {
                                    when (sample.consumer) {
                                        "key" -> RemoteKey("QA control", sample.enabled, { actions++ }, Modifier.width(160.dp))
                                        "button" -> SkinOutlinedButton({ actions++ }, Modifier.width(160.dp), sample.enabled) {
                                            Text("QA control")
                                        }
                                        "field" -> SkinField("QA field", {}, { Text("QA") }, Modifier.width(160.dp))
                                        "switch" -> SkinSwitch(sample.selected, { actions++ }, sample.enabled)
                                        "radio" -> SkinRadio(sample.selected, sample.enabled)
                                        "ring" -> DirectionRing(sample.enabled, { actions++ }, Modifier.size(216.dp)) {}
                                        "stick" -> DirectionPad(sample.enabled, disconnected, { actions++ }, Modifier.size(216.dp))
                                        "dock" -> RemoteDock { Box(Modifier.size(140.dp, 68.dp)) }
                                        "dock-button" -> SkinOutlinedButton(
                                            { actions++ }, Modifier.size(160.dp, 52.dp), sample.enabled,
                                            shape = RoundedCornerShape(12.dp), slot = sample.slot.substringBeforeLast('-'),
                                        ) { Text("QA control") }
                                        "stop-button" -> SkinFilledButton(
                                            { actions++ }, Modifier.size(160.dp, 52.dp), RoundedCornerShape(12.dp),
                                            ComposeColor(0xFFA12018), ComposeColor.White, PaddingValues(4.dp), "dock/stop",
                                            enabled = sample.enabled,
                                        ) { Text("Stop") }
                                        "tabs" -> RemoteNavigation(0) { actions++ }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            for (sample in cases) {
                case.value = sample
                val slot = slots.values.single { it.id == sample.slot }
                val base = slot.fallback?.let(slots::getValue)
                val baselineArchive = writeSlotArchive(activity.cacheDir, "base", listOfNotNull(base), Color.rgb(20, 106, 158))
                val markedArchive = writeSlotArchive(activity.cacheDir, "marked", listOfNotNull(base), Color.rgb(20, 106, 158), slot to marker)
                fun capture(archive: File): Bitmap {
                    val ticket = archive.takeIf { it.isFile }?.let { runBlocking { repository.prepareImport(Uri.fromFile(it)) } }
                    assets.value = ticket?.let { runBlocking { repository.previewCandidate(it, dark = false) } }
                    val root = frame(activity) as View
                    val started = SystemClock.uptimeMillis()
                    if (sample.pressed) touch(root, MotionEvent.ACTION_DOWN, 180f, 210f, started)
                    if (sample.consumer == "field" && sample.selected) {
                        touch(root, MotionEvent.ACTION_DOWN, 180f, 210f, started)
                        touch(root, MotionEvent.ACTION_UP, 180f, 210f, started)
                        assertTrue(frame(activity).semanticsOwner.rootSemanticsNode.nodes().any {
                            it.config.getOrNull(SemanticsProperties.Focused) == true
                        })
                    }
                    val screenshot = raster(frame(activity) as View)
                    if (sample.pressed) touch(root, MotionEvent.ACTION_CANCEL, 180f, 210f, started)
                    val oldAssets = assets.value
                    assets.value = null
                    frame(activity)
                    oldAssets?.images?.values?.forEach { it.bitmap.recycle() }
                    if (ticket != null) runBlocking { repository.discard(ticket) }
                    return screenshot
                }
                val comparison = Bitmap.createBitmap(320, 484, Bitmap.Config.ARGB_8888)
                comparison.eraseColor(Color.WHITE)
                val before = capture(baselineArchive)
                val after = capture(markedArchive)
                val region = android.graphics.Rect(20, 90, 340, 330)
                Canvas(comparison).apply {
                    drawBitmap(before, region, android.graphics.Rect(0, 0, 320, 240), null)
                    drawBitmap(after, region, android.graphics.Rect(0, 244, 320, 484), null)
                }
                var changed = 0
                for (y in 0 until height) for (x in 0 until width) {
                    if (before.getPixel(x, y) != after.getPixel(x, y)) {
                        assertTrue("${sample.slot} changed outside its consumer at ($x,$y)", region.contains(x, y))
                        changed++
                    }
                }
                save(comparison, "roi-${sample.slot.replace('/', '-')}")
                assertTrue("${sample.slot}: $changed changed pixels", changed > 15)
                val sha = java.security.MessageDigest.getInstance("SHA-256").digest(markedArchive.readBytes())
                    .joinToString("") { "%02x".format(it) }
                println("ANDROID_CONTROL_ROI ${sample.slot} ${sample.consumer} ${sample.enabled} ${sample.selected} ${sample.pressed} $changed $sha")
                assertEquals("Cancelled comparison gestures must never dispatch", 0, actions)
                comparison.recycle()
                before.recycle()
                after.recycle()
            }
        } finally {
            rig.pause().stop().destroy()
            disconnected.close()
        }
    }

    @Test
    fun selectedDeviceGlyphUsesTheActualBadgeFill() {
        val app = RuntimeEnvironment.getApplication()
        app.getSharedPreferences("targets", android.content.Context.MODE_PRIVATE).edit()
            .putString("address0", "02:00:00:00:00:42")
            .putString("name0", "Badge host")
            .commit()
        val intent = Intent(app, RemoteSessionService::class.java)
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val coordinator = service.get().coordinator
        val computer = "020000000042"
        coordinator.connect(computer, "badge link", 1)
        val request = coordinator.request(computer, "idle").requestId!!
        coordinator.receiveCommit(request, 9, computer)
        coordinator.markLocalReady()
        coordinator.receiveComputerReady(request, 9)
        val repository = SkinRepository.get(app)
        val slot = SkinContract.load(app.resources.assets).slots.values.single { it.id == "icons/computer" }
        RuntimeEnvironment.setQualifiers("en-w360dp-h640dp-port-mdpi")
        val archive = File(app.cacheDir, "badge-contrast.zip")
        val colors = mapOf("light" to Color.rgb(26, 26, 26), "dark" to Color.rgb(244, 244, 242))
        ZipOutputStream(archive.outputStream()).use { zip ->
            zip.putNextEntry(ZipEntry("skin.json").apply { time = 1577836800000 })
            zip.write("""{"format":"clickpilot-skin","formatVersion":1,"assetContract":{"android":1},"templateRevision":1}""".toByteArray())
            zip.closeEntry()
            for ((theme, ink) in colors) {
                val (w, h) = slot.sourceSize
                val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
                val paint = android.graphics.Paint().apply { color = ink }
                Canvas(bitmap).apply {
                    drawRect(w * .20f, h * .22f, w * .80f, h * .60f, paint)
                    drawRect(w * .40f, h * .60f, w * .60f, h * .78f, paint)
                }
                zip.putNextEntry(ZipEntry("android/$theme/${slot.path}").apply { time = 1577836800000 })
                check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, zip))
                zip.closeEntry()
                bitmap.recycle()
            }
        }
        val id = runBlocking {
            repository.start(false)
            repository.install(repository.prepareImport(Uri.fromFile(archive))).id
        }
        try {
            for ((mode, ink) in listOf(SkinThemeMode.LIGHT to colors.getValue("light"),
                SkinThemeMode.DARK to colors.getValue("dark"))) {
                runBlocking {
                    repository.setThemeMode(mode)
                    repository.select(id)
                }
                val rig = Robolectric.buildActivity(MainActivity::class.java).setup()
                val activity = rig.get()
                try {
                    val starting = frame(activity)
                    val tab = starting.semanticsOwner.rootSemanticsNode.nodes().single {
                        it.config.getOrNull(SemanticsProperties.Role) == Role.Tab &&
                            activity.getString(R.string.devices) in it.labels()
                    }
                    val point = tab.boundsInRoot.center
                    val started = SystemClock.uptimeMillis()
                    touch(starting as View, MotionEvent.ACTION_DOWN, point.x, point.y, started)
                    touch(starting, MotionEvent.ACTION_UP, point.x, point.y, started)
                    val root = frame(activity)
                    val label = root.semanticsOwner.unmergedRootSemanticsNode.nodes().single {
                        "Badge host" in it.labels()
                    }.boundsInRoot
                    // The badge is 36 dp wide and precedes the title across a 10 dp gap.
                    val x = label.left.toInt() - 28
                    val y = label.top.toInt() + 16
                    val screenshot = raster(root as View)
                    val crop = Bitmap.createBitmap(screenshot, x - 16, y - 13, 32, 30)
                    save(crop, "selected-device-glyph-${mode.name.lowercase()}")
                    val stroke = screenshot.getPixel(x, y + 4)
                    val adjacent = screenshot.getPixel(x + 7, y + 4)
                    val ratio = contrast(ComposeColor(stroke), ComposeColor(adjacent))
                    println("DEVICE_BADGE_ROI $mode ($x, ${y + 4}) stroke=$stroke background=$adjacent ratio=$ratio ZIP=${sha256(archive.readBytes())}")
                    assertEquals("The author artwork must remain in the badge", ink, stroke)
                    assertTrue("Badge contrast for $mode: $ratio", ratio >= 3f)
                    crop.recycle()
                    screenshot.recycle()
                } finally {
                    rig.pause().stop().destroy()
                }
            }
        } finally {
            runBlocking {
                repository.select(null)
                repository.remove(id)
            }
            service.destroy()
        }
    }

    @Test
    fun mainActivityDockChoosesArtworkForTransportAndVoiceStates() {
        val cases = listOf(
            DockCase("dock/connect-normal", R.string.connect),
            DockCase("dock/connect-pressed", R.string.connect, pressed = true),
            DockCase("dock/stop-normal", R.string.stop, connecting = true),
            DockCase("dock/stop-pressed", R.string.stop, connecting = true, pressed = true),
            DockCase("dock/send-disabled", R.string.send),
            DockCase("dock/send-normal", R.string.send, ready = true),
            DockCase("dock/send-pressed", R.string.send, ready = true, pressed = true),
            DockCase("dock/voice-disabled", R.string.hold_to_talk),
            DockCase("dock/voice-normal", R.string.hold_to_talk, ready = true),
            DockCase("dock/voice-active", R.string.preparing, ready = true, requestingVoice = true),
        )
        val app = RuntimeEnvironment.getApplication()
        val serviceIntent = Intent(app, RemoteSessionService::class.java)
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        shadowOf(app).setComponentNameAndServiceForBindService(serviceIntent.component, service.get().onBind(serviceIntent))
        val repository = SkinRepository.get(app)
        val slots = SkinContract.load(app.resources.assets).slots
        runBlocking {
            repository.start(false)
            repository.select(null)
            repository.setThemeMode(SkinThemeMode.LIGHT)
        }
        try {
            for (sample in cases) {
                val slot = slots.values.single { it.id == sample.slot }
                val fallback = listOfNotNull(slot.fallback?.let(slots::getValue))
                val baseArchive = writeSlotArchive(app.cacheDir, "dock-base", fallback, Color.rgb(20, 106, 158))
                val markedArchive = writeSlotArchive(
                    app.cacheDir, "dock-marked", fallback, Color.rgb(20, 106, 158), slot to Color.rgb(255, 0, 170),
                )
                val archiveSha = sha256(markedArchive.readBytes())

                fun capture(archive: File): Pair<Bitmap, android.graphics.Rect> {
                    val id = runBlocking {
                        archive.takeIf(File::exists)?.let { repository.install(repository.prepareImport(Uri.fromFile(it))).id }
                    }
                    runBlocking { repository.select(id) }
                    val rig = Robolectric.buildActivity(MainActivity::class.java).setup()
                    val activity = rig.get()
                    try {
                        if (sample.connecting) activity.onStatus("connecting")
                        if (sample.ready) {
                            setDockActivityState(activity, "ready", true)
                            setDockActivityState(activity, "voiceCapable", true)
                        }
                        if (sample.requestingVoice) {
                            // Let the normal appearance commit before input is held by the recording request.
                            val fallbackColor = Color.rgb(20, 106, 158)
                            var rendered = false
                            repeat(40) {
                                if (!rendered) {
                                    val current = raster(frame(activity) as View)
                                    rendered = (580..630).any { y -> (12..220).any { x -> current.getPixel(x, y) == fallbackColor } }
                                    current.recycle()
                                    if (!rendered) Thread.sleep(5)
                                }
                            }
                            assertTrue("Voice appearance must finish applying before a request starts", rendered)
                            setDockActivityState(activity, "voiceRequest", "qa-receipt")
                            MainActivity::class.java.getDeclaredField("requestedAt").apply {
                                isAccessible = true
                                setLong(activity, SystemClock.elapsedRealtime())
                            }
                        }
                        val label = activity.getString(sample.label)
                        val root = frame(activity)
                        val target = root.semanticsOwner.rootSemanticsNode.nodes().filter { node ->
                            node.config.getOrNull(SemanticsProperties.Role) == Role.Button &&
                                node.nodes().any { label in it.labels() }
                        }.minByOrNull { it.boundsInRoot.width * it.boundsInRoot.height }
                        checkNotNull(target) { "${sample.slot}: missing actual dock button '$label'" }
                        val bounds = target.boundsInRoot
                        val region = android.graphics.Rect(
                            bounds.left.toInt(), bounds.top.toInt(),
                            kotlin.math.ceil(bounds.right).toInt(), kotlin.math.ceil(bounds.bottom).toInt(),
                        )
                        val started = SystemClock.uptimeMillis()
                        if (sample.pressed) touch(root as View, MotionEvent.ACTION_DOWN, bounds.center.x, bounds.center.y, started)
                        val screenshot = raster(frame(activity) as View)
                        if (sample.pressed) touch(root as View, MotionEvent.ACTION_CANCEL, bounds.center.x, bounds.center.y, started)
                        return screenshot to region
                    } finally {
                        rig.pause().stop().destroy()
                        runBlocking {
                            repository.select(null)
                            if (id != null) repository.remove(id)
                        }
                    }
                }

                val (before, bounds) = capture(baseArchive)
                val (after, markedBounds) = capture(markedArchive)
                assertEquals(sample.slot, bounds, markedBounds)
                var changed = 0
                for (y in bounds.top until bounds.bottom) for (x in bounds.left until bounds.right) {
                    if (before.getPixel(x, y) != after.getPixel(x, y)) changed++
                }
                val tile = android.graphics.Rect(0, 0, bounds.width(), bounds.height())
                val sheet = Bitmap.createBitmap(tile.width(), tile.height() * 2 + 4, Bitmap.Config.ARGB_8888)
                sheet.eraseColor(Color.WHITE)
                Canvas(sheet).apply {
                    drawBitmap(before, bounds, tile, null)
                    tile.offset(0, bounds.height() + 4)
                    drawBitmap(after, bounds, tile, null)
                }
                save(sheet, "activity-${sample.slot.replace('/', '-')}")
                sheet.recycle()
                before.recycle()
                after.recycle()
                assertTrue("${sample.slot}: $changed changed pixels", changed > 15)
                println("ANDROID_ACTIVITY_ROI ${sample.slot} ${bounds.left} ${bounds.top} ${bounds.right} ${bounds.bottom} $changed $archiveSha")
            }
        } finally {
            runBlocking { repository.select(null) }
            service.destroy()
        }
    }

    private data class DockCase(
        val slot: String,
        val label: Int,
        val ready: Boolean = false,
        val connecting: Boolean = false,
        val pressed: Boolean = false,
        val requestingVoice: Boolean = false,
    )

    @Suppress("UNCHECKED_CAST")
    private fun <T> setDockActivityState(activity: MainActivity, name: String, value: T) {
        val field = MainActivity::class.java.getDeclaredField("$name\$delegate")
        field.isAccessible = true
        (field.get(activity) as androidx.compose.runtime.MutableState<T>).value = value
    }

    private data class SlotCase(
        val slot: String,
        val consumer: String,
        val enabled: Boolean = true,
        val selected: Boolean = false,
        val pressed: Boolean = false,
    )

    private fun writeSlotArchive(
        directory: File,
        name: String,
        required: List<SkinSlot>,
        baseColor: Int,
        requested: Pair<SkinSlot, Int>? = null,
    ): File {
        val archive = File(directory, "control-$name.clickpilotskin")
        val entries = required.map { it to baseColor } + listOfNotNull(requested)
        if (entries.isEmpty()) {
            if (archive.exists()) check(archive.delete())
            return archive
        }
        ZipOutputStream(archive.outputStream()).use { zip ->
            zip.putNextEntry(ZipEntry("skin.json").also { it.time = 1577836800000 })
            zip.write("""{"format":"clickpilot-skin","formatVersion":1,"assetContract":{"android":1},"templateRevision":1}""".toByteArray())
            zip.closeEntry()
            for ((slot, color) in entries) {
                val bitmap = Bitmap.createBitmap(slot.sourceSize[0], slot.sourceSize[1], Bitmap.Config.ARGB_8888)
                bitmap.eraseColor(color)
                zip.putNextEntry(ZipEntry("android/light/${slot.path}").also { it.time = 1577836800000 })
                check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, zip))
                zip.closeEntry()
                bitmap.recycle()
            }
        }
        return archive
    }

    @Test
    fun outlineButtonUsesAnInkThatIsReadableOnItsActualFill() {
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val original = solid("controls/button-normal", Color.WHITE)
        try {
            rig.get().setContent {
                RemoteTheme {
                    CompositionLocalProvider(LocalSkinAssets provides SkinAssets(images = mapOf(original.slot.id to original))) {
                        Box(Modifier.fillMaxSize().background(ComposeColor.White), contentAlignment = Alignment.Center) {
                            SkinOutlinedButton(onClick = {}, ink = ComposeColor.White, fill = ComposeColor.White) {
                                Text("Readable action")
                            }
                        }
                    }
                }
            }
            val root = frame(rig.get())
            val label = root.semanticsOwner.rootSemanticsNode.nodes().last { "Readable action" in it.labels() }
            val bounds = label.boundsInRoot
            val image = raster(root as View)
            val darkPixels = (bounds.left.toInt() + 2 until bounds.right.toInt() - 2).sumOf { x ->
                (bounds.top.toInt() + 2 until bounds.bottom.toInt() - 2).count { y ->
                    Color.red(image.getPixel(x, y)) < 120
                }
            }
            assertTrue("White ink must be replaced when the final fill is white", darkPixels > 20)
            save(image, "mobile-outline-contrast")
            image.recycle()
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun enabledDirectionRingBoundaryHasContrastOnBothDefaultThemes() {
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val activity = rig.get()
        val dark = mutableStateOf(false)
        try {
            activity.setContent {
                CompositionLocalProvider(LocalSkinAssets provides SkinAssets(dark = dark.value)) {
                    RemoteTheme {
                        Box(
                            Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background),
                            contentAlignment = Alignment.Center,
                        ) {
                            DirectionRing(enabled = true, onArrow = {}, modifier = Modifier.size(200.dp)) {}
                        }
                    }
                }
            }
            for (darkTheme in listOf(false, true)) {
                dark.value = darkTheme
                val image = raster(frame(activity) as View)
                val x = image.width / 2
                val edge = image.height / 2 - 100
                val rim = ComposeColor(image.getPixel(x, edge)).luminance()
                val background = ComposeColor(image.getPixel(x, edge - 2)).luminance()
                val ratio = (maxOf(rim, background) + .05f) / (minOf(rim, background) + .05f)
                save(image, "mobile-direction-ring-boundary-${if (darkTheme) "dark" else "light"}")
                image.recycle()
                assertTrue("Direction ring boundary dark=$darkTheme contrast=$ratio", ratio >= 3f)
            }
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun appearancePanelIsVisibleAwayFromTheEdge() {
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val asset = solid("surfaces/panel", Color.CYAN)
        val repository = SkinRepository(rig.get())
        val session = SkinSession(repository)
        val documents = SkinDocuments({}, {})
        try {
            rig.get().setContent {
                RemoteTheme {
                    CompositionLocalProvider(LocalSkinAssets provides SkinAssets(images = mapOf(asset.slot.id to asset))) {
                        AppearanceSettings(session, SkinState(), documents)
                    }
                }
            }
            val image = raster(frame(rig.get()) as View)
            val accentPixels = (24 until width - 24).sumOf { x ->
                (8 until height / 2).count { y -> image.getPixel(x, y) == Color.CYAN }
            }
            assertTrue("The panel interior should show the imported texture", accentPixels > 100)
            save(image, "mobile-appearance-panel")
            image.recycle()
        } finally {
            rig.pause().stop().destroy()
        }
    }

    @Test
    fun mainPagesRenderWithCompleteSkinAndRetainNavigationAndDeviceAction() = renderMainPages(builtIn = false)

    @Test
    fun builtInEva08RendersAllPagesAndCanBeSelectedAndRestoredInDevices() {
        org.junit.Assume.assumeTrue("private sample artwork", com.clickpilot.mobile.BuildConfig.PRIVATE_BUILTIN_SKINS)
        renderMainPages(builtIn = true)
    }

    private fun renderMainPages(builtIn: Boolean) {
        val locale = System.getenv("CLK_ANDROID_SAMPLE_LANGUAGE") ?: "en"
        val scale = System.getenv("CLK_ANDROID_SAMPLE_FONT_SCALE")?.toFloat() ?: 1f
        RuntimeEnvironment.setQualifiers("$locale-w360dp-h640dp-port-mdpi")
        RuntimeEnvironment.setFontScale(scale)
        val app = RuntimeEnvironment.getApplication()
        val intent = Intent(app, RemoteSessionService::class.java)
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val repository = SkinRepository.get(app)
        val external = System.getenv("CLK_ANDROID_SAMPLE")
        val archive = if (builtIn) null else external?.let(::File)
            ?: File(requireNotNull(System.getProperty("clickpilot.skin.fixtures")), "v1-complete-android.zip")
        val archiveName = archive?.name ?: EVA08_ASSET.substringAfterLast('/')
        val theme = System.getenv("CLK_ANDROID_SAMPLE_THEME")?.let { SkinThemeMode.valueOf(it) } ?: SkinThemeMode.LIGHT
        val bytes = archive?.readBytes() ?: app.assets.open(EVA08_ASSET).use { it.readBytes() }
        val archiveSha = sha256(bytes)
        println("Sample $archiveName SHA256=$archiveSha theme=$theme locale=$locale fontScale=$scale 360x640 mdpi")
        val selectedId = runBlocking {
            repository.start(false)
            repository.select(null)
            repository.setThemeMode(theme)
            if (archive == null) EVA08_ID else repository.install(repository.prepareImport(Uri.fromFile(archive))).id
        }
        val pages = listOf("direction", "touchpad", "library", "devices")
        val captions = listOf(R.string.directions, R.string.touchpad, R.string.library, R.string.devices)
        val defaultColors = mutableListOf<Int>()
        val defaults = mutableListOf<Bitmap>()
        val expectBuiltin = System.getenv("CLK_ANDROID_EXPECT_BUILTIN") == "1"
        val authorPreview = System.getenv("CLK_ANDROID_AUTHOR_PREVIEW") == "1"
        try {
            for (custom in listOf(false, true)) {
                runBlocking { repository.select(if (custom) selectedId else null) }
                val rig = Robolectric.buildActivity(MainActivity::class.java).setup()
                try {
                    val activity = rig.get()
                    pages.forEachIndexed { index, name ->
                        val caption = activity.getString(captions[index])
                        val startingRoot = frame(activity)
                        val tab = startingRoot.semanticsOwner.rootSemanticsNode.nodes().single {
                            it.config.getOrNull(SemanticsProperties.Role) == Role.Tab && caption in it.labels()
                        }
                        val point = tab.boundsInRoot.center
                        val started = SystemClock.uptimeMillis()
                        touch(startingRoot as View, MotionEvent.ACTION_DOWN, point.x, point.y, started)
                        touch(startingRoot, MotionEvent.ACTION_UP, point.x, point.y, started)
                        var active = false
                        var root = frame(activity)
                        for (attempt in 0 until 30) {
                            root = frame(activity)
                            active = root.semanticsOwner.rootSemanticsNode.nodes().any {
                                it.config.getOrNull(SemanticsProperties.Role) == Role.Tab &&
                                    it.config.getOrNull(SemanticsProperties.Selected) == true && caption in it.labels()
                            }
                            if (active) break
                            Thread.sleep(2)
                        }
                        assertTrue("Navigation selection for $name with custom=$custom", active)
                        val children = root.semanticsOwner.rootSemanticsNode.nodes()
                        val tabs = children.filter { it.config.getOrNull(SemanticsProperties.Role) == Role.Tab }
                        assertEquals(4, tabs.size)
                        assertTrue(tabs.all { it.config.contains(SemanticsActions.OnClick) })
                        val connect = activity.getString(R.string.connect)
                        assertTrue("Connect lost on $name with custom=$custom", children.any { child ->
                            child.config.contains(SemanticsActions.OnClick) &&
                                child.boundsInRoot.width >= 48 && child.boundsInRoot.height >= 48 &&
                                child.nodes().any { connect in it.labels() }
                        })
                        var screenshot = raster(root as View)
                        if (custom && expectBuiltin) {
                            val before = IntArray(width * height)
                            val after = IntArray(width * height)
                            defaults[index].getPixels(before, 0, width, 0, 0, width, height)
                            screenshot.getPixels(after, 0, width, 0, 0, width, height)
                            val difference = before.indices.count { pixel -> before[pixel] != after[pixel] }
                            println("Unedited template $name: $difference / ${before.size} pixels changed")
                            assertTrue("The unedited template changed $name", difference <= before.size / 100)
                        } else if (custom && !authorPreview) {
                            for (attempt in 0 until 25) {
                                if (screenshot.getPixel(5, 45) != defaultColors[index]) break
                                screenshot.recycle()
                                Thread.sleep(2)
                                screenshot = raster(frame(activity) as View)
                            }
                            assertNotEquals("Header artwork should render on $name", defaultColors[index], screenshot.getPixel(5, 45))
                        } else if (!custom) {
                            defaultColors += screenshot.getPixel(5, 45)
                            if (expectBuiltin) defaults += screenshot.copy(Bitmap.Config.ARGB_8888, false)
                        }
                        val identity = if (custom) "${archiveName.substringBeforeLast('.')}-${archiveSha.take(12)}" else "builtin"
                        val rasterName = "mobile-$identity-${theme.name.lowercase()}-$locale-$scale-$name"
                        save(screenshot, rasterName)
                        saveReadabilityGeometry(root, rasterName)
                        screenshot.recycle()
                        if ((builtIn || external != null) && custom && !expectBuiltin && name == "devices") {
                            val heading = activity.getString(R.string.skin_heading)
                            compose.onNodeWithText(heading).performScrollTo().performClick()
                            val importAction = activity.getString(R.string.skin_import)
                            compose.onNodeWithText(importAction).performScrollTo()
                            val expandedRoot = frame(activity)
                            val expanded = raster(expandedRoot as View)
                            val expandedName = "mobile-$identity-${theme.name.lowercase()}-$locale-$scale-appearance-expanded"
                            save(expanded, expandedName)
                            saveReadabilityGeometry(expandedRoot, expandedName)
                            expanded.recycle()
                            if (builtIn) {
                                compose.onNodeWithText(activity.getString(R.string.skin_restore)).performScrollTo().performClick()
                                compose.waitUntil(10_000) { repository.state.value.activeId == null }
                                compose.waitForIdle()
                                val choice = activity.getString(R.string.skin_eva08_builtin)
                                compose.onNodeWithText(choice).performScrollTo().performClick()
                                compose.waitUntil(10_000) { repository.state.value.activeId == EVA08_ID }
                            }
                        }
                    }
                } finally {
                    rig.pause().stop().destroy()
                }
            }
        } finally {
            defaults.forEach { it.recycle() }
            runBlocking {
                repository.select(null)
                if (!builtIn) repository.remove(selectedId)
            }
            service.destroy()
        }
    }

    private fun exerciseRing(edge: Int, assets: SkinAssets?): Pair<Map<String, androidx.compose.ui.geometry.Rect>, Int> {
        val rig = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val sent = mutableListOf<String>()
        try {
            val activity = rig.get()
            activity.setContent {
                CompositionLocalProvider(LocalSkinAssets provides assets) {
                    RemoteTheme {
                        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                            DirectionRing(true, { sent += it }, Modifier.size(edge.dp)) {}
                        }
                    }
                }
            }
            val root = frame(activity)
            val view = root as View
            val x = width / 2f
            val y = height / 2f
            val arrow = edge * .33f
            val northSample = (y - edge * .45f).toInt()
            val eastSample = (x + edge * .45f).toInt()
            val nodes = root.semanticsOwner.rootSemanticsNode.arrows()
            assertEquals(4, nodes.size)
            val initial = raster(view)
            save(initial, "ring-$edge-${if (assets == null) "default" else "custom"}")
            val pixel = initial.getPixel(x.toInt(), northSample)
            if (assets != null) {
                assertEquals(normal, pixel)
                assertEquals(well, initial.getPixel(x.toInt(), y.toInt()))
            }
            initial.recycle()

            val start = SystemClock.uptimeMillis()
            touch(view, MotionEvent.ACTION_DOWN, x, y - arrow, start)
            if (assets != null) {
                val drawing = raster(frame(activity) as View)
                assertEquals(pressed, drawing.getPixel(x.toInt(), northSample))
                assertEquals(normal, drawing.getPixel(eastSample, y.toInt()))
                assertEquals(well, drawing.getPixel(x.toInt(), y.toInt()))
                save(drawing, "ring-$edge-pressed")
                drawing.recycle()
            }
            touch(view, MotionEvent.ACTION_UP, x, y - arrow, start)
            fun tap(x: Float, y: Float) {
                val time = SystemClock.uptimeMillis()
                touch(view, MotionEvent.ACTION_DOWN, x, y, time)
                touch(view, MotionEvent.ACTION_UP, x, y, time)
            }
            tap(x - arrow, y)
            tap(x + arrow, y)
            tap(x, y + arrow)
            tap(x + arrow * .9f, y - arrow * .9f)
            tap(x, y)
            assertEquals(
                listOf("keyboard.arrow.up", "keyboard.arrow.left", "keyboard.arrow.right", "keyboard.arrow.down"),
                sent,
            )
            return nodes to pixel
        } finally {
            rig.pause().stop().destroy()
        }
    }

    private fun frame(activity: ComponentActivity): RootForTest {
        val decor = activity.window.decorView
        repeat(5) {
            compose.waitForIdle()
            decor.forceLayout()
            decor.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
            decor.layout(0, 0, width, height)
            decor.composeRoot()?.measureAndLayoutForTest()
        }
        return requireNotNull(decor.composeRoot())
    }

    private fun raster(view: View) = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888).also {
        view.draw(Canvas(it))
    }

    private fun touch(view: View, type: Int, x: Float, y: Float, started: Long) {
        val event = MotionEvent.obtain(started, SystemClock.uptimeMillis(), type, x, y, 0).apply {
            source = InputDevice.SOURCE_TOUCHSCREEN
        }
        try {
            view.dispatchTouchEvent(event)
        } finally {
            event.recycle()
        }
    }

    private fun touchPair(view: View, action: Int, started: Long) {
        val props = Array(2) { index ->
            MotionEvent.PointerProperties().apply { id = index; toolType = MotionEvent.TOOL_TYPE_FINGER }
        }
        val points = Array(2) { index ->
            MotionEvent.PointerCoords().apply { x = 45f + 25f * index; y = 90f + 10f * index; pressure = 1f; size = 1f }
        }
        val event = MotionEvent.obtain(
            started, SystemClock.uptimeMillis(), action, 2, props, points, 0, 0,
            1f, 1f, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0,
        )
        try {
            view.dispatchTouchEvent(event)
        } finally {
            event.recycle()
        }
    }

    private fun View.composeRoot(): RootForTest? {
        if (this is RootForTest) return this
        if (this is ViewGroup) for (index in 0 until childCount) {
            getChildAt(index).composeRoot()?.let { return it }
        }
        return null
    }

    private fun SemanticsNode.arrows(): Map<String, androidx.compose.ui.geometry.Rect> {
        val names = config.getOrNull(SemanticsProperties.ContentDescription).orEmpty()
        val own = names.associateWith { boundsInRoot }
        return own + children.flatMap { it.arrows().entries }.associate { it.toPair() }
    }

    private fun SemanticsNode.nodes(): List<SemanticsNode> = listOf(this) + children.flatMap { it.nodes() }

    private fun SemanticsNode.labels(): List<String> =
        config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } +
            config.getOrNull(SemanticsProperties.ContentDescription).orEmpty()

    private fun solid(id: String, color: Int): SkinBitmap {
        val size = 32
        val bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888).apply { eraseColor(color) }
        val blank = listOf(0, 0, 0, 0)
        return SkinBitmap(bitmap, SkinSlot(id, "$id.png", "fit", listOf(size, size), blank, blank, listOf(0, 0), null))
    }

    private fun saveReadabilityGeometry(root: RootForTest, name: String) {
        val folder = System.getenv("CLICKPILOT_READABILITY_ROIS")?.let(::File) ?: return
        check(folder.isDirectory || folder.mkdirs())
        val nodes = root.semanticsOwner.unmergedRootSemanticsNode.nodes()
        val rows = nodes.mapNotNull { node ->
            val text = node.config.getOrNull(SemanticsProperties.Text).orEmpty().joinToString(" ") { it.text }
            val description = node.config.getOrNull(SemanticsProperties.ContentDescription).orEmpty().joinToString(" ")
            if (text.isEmpty() && description.isEmpty()) return@mapNotNull null
            val box = node.boundsInRoot
            listOf(text, description, node.config.contains(SemanticsProperties.Disabled),
                node.config.getOrNull(SemanticsProperties.Selected) ?: "N/A", box.left, box.top, box.right, box.bottom)
                .joinToString("\t") { it.toString().replace(Regex("[\\t\\r\\n]"), " ") }
        }
        File(folder, "$name.tsv").writeText(
            (listOf("text\tdescription\tdisabled\tselected\tx0\ty0\tx1\ty1") + rows).joinToString("\n", postfix = "\n")
        )
    }

    private fun save(bitmap: Bitmap, name: String) {
        val folder = File(System.getenv("CLK_ANDROID_PREVIEW_DIR") ?: "build/reports/skin-visual")
        require(folder.isDirectory || folder.mkdirs())
        File(folder, "$name.png").outputStream().use {
            check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it))
        }
    }

    private companion object {
        const val width = 360
        const val height = 640
        val normal = Color.rgb(32, 133, 189)
        val pressed = Color.rgb(227, 82, 121)
        val well = Color.rgb(231, 196, 94)
    }
}
