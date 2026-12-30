package com.clickpilot.mobile

import android.graphics.Bitmap
import com.clickpilot.mobile.control.ComputerStore
import android.graphics.Canvas
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.text.TextLayoutResult
import java.io.File
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [32])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@OptIn(ExperimentalComposeUiApi::class, ExperimentalTestApi::class)
class RemoteLayoutMatrixTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private fun View.composeRoot(): RootForTest? {
        if (this is RootForTest) return this
        if (this is ViewGroup) for (index in 0 until childCount) {
            getChildAt(index).composeRoot()?.let { return it }
        }
        return null
    }

    private fun SemanticsNode.tree(): List<SemanticsNode> = listOf(this) + children.flatMap { it.tree() }
    private fun SemanticsNode.labels(): List<String> =
        config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } +
            config.getOrNull(SemanticsProperties.ContentDescription).orEmpty()

    private fun SemanticsNode.visible() = boundsInRoot.width > 0 && boundsInRoot.height > 0

    @Test fun connectionRecoveryStepsFitAtDoubleFontSize() {
        for (locale in listOf("en", "zh-rCN")) {
            checkNotices(locale, 320, 640)
            checkNotices(locale, 480, 320)
            checkNotices(locale, 568, 320)
            checkNotices(locale, 640, 360)
        }
    }

    @Test fun denialGuidanceSurvivesRecreationButCannotReturnAfterAnotherAttempt() {
        withDeniedControl { controller, denied ->
            controller.recreate()
            compose.onNode(denied).assertIsDisplayed()
            // A new attempt with no bonded radio has its own recovery action.
            compose.onNode(hasText(controller.get().getString(R.string.connect))).performClick()
            compose.onNode(denied).assertDoesNotExist()
            controller.recreate()
            compose.onNode(denied).assertDoesNotExist()
        }
    }

    @Test fun denialGuidanceDoesNotFollowTheUserToAnotherComputer() {
        withDeniedControl { controller, denied ->
            val screen = controller.get()
            val list = screen.getString(R.string.computer_list)
            compose.onNode(hasText(list) or hasContentDescription(list)).performClick()
            compose.onNode(denied).assertIsDisplayed()
            compose.onAllNodes(hasText(screen.getString(R.string.manage)))[1].performScrollTo().performClick()
            compose.onNode(hasText(screen.getString(R.string.settings_for_computer, "Desk 2"))).assertExists()
            compose.onNode(denied).assertDoesNotExist()
            controller.recreate()
            compose.onNode(denied).assertDoesNotExist()
        }
    }

    private fun withDeniedControl(check: (ActivityController<MainActivity>, SemanticsMatcher) -> Unit) {
        val app = RuntimeEnvironment.getApplication()
        val desks = (1..2).fold(emptyList<ComputerStore.Computer>()) { rows, index ->
            ComputerStore.add(rows, "AA:BB:CC:DD:EE:0$index", "Desk $index")
        }
        app.getSharedPreferences("targets", android.content.Context.MODE_PRIVATE).edit()
            .putString("computers_schema2", ComputerStore.save(desks))
            .putString("viewed_computer_address", desks.first().address).commit()
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        val intent = android.content.Intent(app, RemoteSessionService::class.java)
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val controller = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            compose.waitForIdle()
            val denied = hasText(controller.get().getString(R.string.control_authorization_required))
            service.get().onMessage(JSONObject().put("type", "control_connect_failed").put("code", "unauthorized"))
            compose.onNode(denied).assertIsDisplayed()
            check(controller, denied)
            assertNull(service.get().coordinator.snapshot().active)
        } finally {
            controller.pause().stop().destroy()
            service.destroy()
        }
    }

    private fun withLargeTextWindow(
        locale: String, width: Int, height: Int, check: (MainActivity, () -> RootForTest) -> Unit,
    ) {
        val orientation = if (width > height) "land" else "port"
        RuntimeEnvironment.setQualifiers("$locale-w${width}dp-h${height}dp-$orientation-mdpi")
        RuntimeEnvironment.setFontScale(2f)
        val app = RuntimeEnvironment.getApplication()
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        val intent = android.content.Intent(app, RemoteSessionService::class.java)
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val controller = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            val activity = controller.get()
            val decor = activity.window.decorView
            fun frame(): RootForTest {
                compose.waitForIdle()
                decor.forceLayout()
                decor.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
                decor.layout(0, 0, width, height)
                val root = requireNotNull(decor.composeRoot())
                root.measureAndLayoutForTest()
                assertEquals(2f, root.density.fontScale, .01f)
                return root
            }
            frame()
            check(activity, ::frame)
        } finally {
            controller.pause().stop().destroy()
            service.destroy()
        }
    }

    private fun checkNotices(locale: String, width: Int, height: Int) {
        withLargeTextWindow(locale, width, height) { activity, frame ->
            for (code in listOf("unauthorized", "capacity_exceeded", "capability_insufficient", "unknown")) {
                activity.onMessage(JSONObject().put("type", "control_connect_failed").put("code", code))
                val root = frame()
                val caption = "$locale ${width}x$height $code"
                val expected = activity.getString(controlConnectionErrorResource(code))
                assertNoticeFits(root, expected, caption)
            }
        }
    }

    @Test fun unavailableBluetoothPointsToQuickSettingsEvenWithNearbyPermission() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(android.Manifest.permission.BLUETOOTH_CONNECT)
        val adapter = requireNotNull(app.getSystemService(android.bluetooth.BluetoothManager::class.java).adapter)
        shadowOf(adapter).setState(android.bluetooth.BluetoothAdapter.STATE_OFF)
        val desk = ComputerStore.add(emptyList(), "AA:BB:CC:DD:EE:01", "Desk")
        app.getSharedPreferences("targets", android.content.Context.MODE_PRIVATE).edit()
            .putString("computers_schema2", ComputerStore.save(desk)).commit()
        for ((locale, action) in listOf("en" to "Quick Settings", "zh-rCN" to "控制中心")) {
            for ((width, height) in listOf(320 to 640, 480 to 320, 568 to 320, 640 to 360)) {
                withLargeTextWindow(locale, width, height) { activity, frame ->
                    compose.onNode(hasText(activity.getString(R.string.connect))).performClick()
                    val message = activity.getString(R.string.enable_bluetooth)
                    assertNoticeFits(frame(), message, "$locale ${width}x$height radio unavailable")
                    assertTrue(message, action in message)
                    compose.onNode(hasText(activity.getString(R.string.connect))).assertIsDisplayed()
                }
            }
        }
    }

    private fun assertNoticeFits(root: RootForTest, expected: String, caption: String) {
        val notice = root.semanticsOwner.unmergedRootSemanticsNode.tree().single { expected in it.labels() }
        assertTrue(caption, notice.visible())
        // Semantics still expose the full string when the actual label is ellipsized.
        val layouts = mutableListOf<TextLayoutResult>()
        assertTrue(caption, notice.config[SemanticsActions.GetTextLayoutResult].action!!.invoke(layouts))
        val text = layouts.single()
        assertEquals(caption, text.size.height.toFloat(), notice.boundsInRoot.height, 1f)
        assertFalse(caption, text.isLineEllipsized(text.lineCount - 1))
        assertEquals(caption, expected.length, text.getLineEnd(text.lineCount - 1, visibleEnd = true))
    }

    @Test fun shortLandscapeWindowsKeepPointerControlsReachable() {
        for (locale in listOf("en", "zh-rCN")) {
            // A 360 dp display can have much less space left after system bars.
            withLargeTextWindow(locale, 640, 312) { activity, frame ->
                fun nodes() = frame().semanticsOwner.rootSemanticsNode.tree()
                fun bounds(id: Int) = nodes().first { activity.getString(id) in it.labels() }.boundsInRoot
                fun reachable(id: Int) {
                    val rect = bounds(id)
                    assertTrue("$locale ${activity.getString(id)} $rect", rect.width >= 48 && rect.height >= 48)
                }
                activity.onMessage(JSONObject().put("type", "control_connect_failed").put("code", "unauthorized"))
                reachable(R.string.stick_description)
                fun checkDisabled(id: Int) {
                    val node = nodes().single { activity.getString(id) in it.labels() }
                    assertTrue(activity.getString(id), SemanticsProperties.Disabled in node.config)
                }
                checkDisabled(R.string.stick_description)
                reachable(R.string.connect)
                val clicks = listOf(R.string.left_click, R.string.right_click, R.string.enter)
                clicks.forEach(::reachable)
                // Icon-only shortcuts still expose their full accessible names.
                listOf(R.string.action_window_switch_app, R.string.action_keyboard_escape,
                    R.string.shortcut_backspace).forEach(::reachable)
                reachable(R.string.computer_list)
                val touchpad = nodes().single { it.config.getOrNull(SemanticsProperties.Role) == Role.Tab &&
                    activity.getString(R.string.touchpad) in it.labels() }
                assertTrue(touchpad.config[SemanticsActions.OnClick].action!!.invoke())
                activity.onStatus("connecting")
                reachable(R.string.stop)
                val area = bounds(R.string.pad_description)
                checkDisabled(R.string.pad_description)
                assertTrue("$locale pad $area", area.width >= 176 && area.height >= 160)
                assertTrue(clicks.all { bounds(it).top >= area.bottom })
            }
        }
    }

    @Test fun managingAnEighthSavedComputerKeepsTheFirstActive() {
        RuntimeEnvironment.setQualifiers("en-w320dp-h640dp-port-mdpi")
        RuntimeEnvironment.setFontScale(1f)
        val app = RuntimeEnvironment.getApplication()
        val records = (1..8).fold(emptyList<ComputerStore.Computer>()) { current, index ->
            val address = "AA:BB:CC:DD:EE:0$index"
            ComputerStore.add(current, address, if (index == 1 || index == 8) "Same desk" else "Desk $index")
        }
        val ninth = runCatching { ComputerStore.add(records, "AA:BB:CC:DD:EE:09", "Ninth") }.exceptionOrNull()
        assertEquals("capacity_exceeded", ninth?.message)
        assertEquals(records, ComputerStore.add(records, records.first().address, "Duplicate"))
        val prefs = app.getSharedPreferences("targets", android.content.Context.MODE_PRIVATE)
        prefs.edit().putString("computers_schema2", ComputerStore.save(records)).commit()
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        val intent = android.content.Intent(app, RemoteSessionService::class.java)
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val coordinator = service.get().coordinator
        val activeId = "AABBCCDDEE01"
        coordinator.connect(activeId, "active socket", 1)
        val request = coordinator.request(activeId, "idle").requestId!!
        coordinator.receiveCommit(request, 3, activeId)
        coordinator.markLocalReady()
        val grant = coordinator.receiveComputerReady(request, 3).active
        val activity = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            val screen = activity.get()
            val decor = screen.window.decorView
            fun nodes(): List<SemanticsNode> {
                compose.waitForIdle()
                decor.forceLayout()
                decor.measure(View.MeasureSpec.makeMeasureSpec(320, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(640, View.MeasureSpec.EXACTLY))
                decor.layout(0, 0, 320, 640)
                val root = requireNotNull(decor.composeRoot())
                root.measureAndLayoutForTest()
                return root.semanticsOwner.rootSemanticsNode.tree()
            }
            val devices = screen.getString(R.string.devices)
            val tab = nodes().single { it.config.getOrNull(SemanticsProperties.Role) == Role.Tab && devices in it.labels() }
            assertTrue(tab.config[SemanticsActions.OnClick].action!!.invoke())
            val current = nodes().single { it.labels().any { label -> label.contains("EE:01 · Current control") } }
            assertTrue(current.visible())
            val eighthLabel = "EE:08 · Saved · Offline"
            compose.onNode(hasText(eighthLabel)).performScrollTo()
            val eighth = nodes().single { eighthLabel in it.labels() }
            assertTrue(eighth.visible())
            val manage = screen.getString(R.string.manage)
            val row = generateSequence(eighth) { it.parent }.first { node -> node.tree().any { manage in it.labels() } }
            val manageEighth = row.tree().single { manage in it.labels() }
            assertTrue(manageEighth.config[SemanticsActions.OnClick].action!!.invoke())
            val updated = nodes()
            assertEquals(records.last().address, prefs.getString("viewed_computer_address", null))
            assertEquals(grant, coordinator.snapshot().active)
            assertTrue(updated.any { screen.getString(R.string.settings_for_computer, "Same desk") in it.labels() })
            val add = updated.single { screen.getString(R.string.add_computer) in it.labels() }
            assertTrue(add.config.contains(SemanticsProperties.Disabled))
        } finally {
            activity.pause().stop().destroy()
            service.destroy()
        }
    }

    @Test fun bothLanguagesAtThreeWidthsAndFontScales() {
        for (locale in listOf("en", "zh-rCN")) {
            for (width in listOf(320, 360, 411)) {
                for (scale in listOf(1f, 1.3f, 2f)) checkLayout(locale, width, scale)
            }
        }
    }

    private fun checkLayout(locale: String, width: Int, scale: Float) {
        val caption = "$locale ${width}dp font=$scale"
        RuntimeEnvironment.setQualifiers("$locale-w${width}dp-h640dp-port-mdpi")
        RuntimeEnvironment.setFontScale(scale)
        val app = RuntimeEnvironment.getApplication()
        val checkSettings = width == 360 && scale == 1f
        val oldStrength = if (locale == "en") "LIGHT" else "STRONG"
        if (checkSettings) app.getSharedPreferences("targets", android.content.Context.MODE_PRIVATE)
            .edit().putString("feedbackStrength", oldStrength).remove("keySoundLevel").apply()
        val notificationsAllowed = locale == "en"
        val manager = app.getSystemService(android.app.NotificationManager::class.java)
        shadowOf(manager).setNotificationsEnabled(notificationsAllowed)
        val service = Robolectric.buildService(RemoteSessionService::class.java).create()
        val intent = android.content.Intent(app, RemoteSessionService::class.java)
        shadowOf(app).setComponentNameAndServiceForBindService(intent.component, service.get().onBind(intent))
        val controller = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            val activity = controller.get()
            val decor = activity.window.decorView
            fun frame() {
                repeat(3) {
                    compose.waitForIdle()
                    decor.forceLayout()
                    decor.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(640, View.MeasureSpec.EXACTLY))
                    decor.layout(0, 0, width, 640)
                    decor.composeRoot()?.measureAndLayoutForTest()
                }
            }
            frame()
            val root = requireNotNull(decor.composeRoot()) { caption }
            assertEquals(caption, scale, root.density.fontScale, .01f)
            assertEquals(caption, 1f, root.density.density, .01f)
            fun nodes() = root.semanticsOwner.rootSemanticsNode.tree()
            fun visibleLabel(label: String, page: Int) = nodes().firstOrNull { label in it.labels() && it.visible() }
                ?: error("$caption page=$page missing visible '$label'; visible=" +
                    nodes().map { it.labels() to it.boundsInRoot })
            val titles = listOf(R.string.directions, R.string.touchpad, R.string.library, R.string.devices)
                .map { activity.getString(it) }
            val clickKeys = listOf(R.string.left_click, R.string.right_click, R.string.enter)
            val shortcuts = listOf(R.string.action_window_switch_app, R.string.action_keyboard_escape, R.string.shortcut_backspace)
            var dockBounds: List<Rect>? = null
            var clickBounds: List<Rect>? = null
            assertEquals(caption, if (locale == "en") "Send" else "发送", activity.getString(R.string.send))
            assertEquals(caption, if (locale == "en") "Backspace" else "退格", activity.getString(R.string.shortcut_backspace))
            if (locale == "zh-rCN") {
                assertEquals("$caption compact switch label", "切换\n应用",
                    activity.getString(R.string.shortcut_switch_app_multiline))
            }
            for ((page, title) in titles.withIndex()) {
                val tab = nodes().single { it.config.getOrNull(SemanticsProperties.Role) == Role.Tab && title in it.labels() }
                assertTrue("$caption tab=$title", tab.visible())
                assertTrue(tab.config[SemanticsActions.OnClick].action!!.invoke())
                frame()
                val selected = nodes().single { it.config.getOrNull(SemanticsProperties.Role) == Role.Tab &&
                    it.config.getOrNull(SemanticsProperties.Selected) == true }
                assertTrue("$caption page=$page", title in selected.labels())
                val nav = nodes().filter { it.config.getOrNull(SemanticsProperties.Role) == Role.Tab }
                assertEquals(caption, 4, nav.size)
                assertTrue("$caption clipped navigation", nav.all { it.boundsInRoot.width >= 48 && it.boundsInRoot.height >= 48 })
                assertEquals("$caption uneven tab heights", 1, nav.map { it.boundsInRoot.height }.distinct().size)
                val talk = visibleLabel(activity.getString(R.string.hold_to_talk), page)
                val send = visibleLabel(activity.getString(R.string.send), page)
                assertTrue("$caption clipped talk/send", listOf(talk, send).all {
                    it.boundsInRoot.width >= 48 && it.boundsInRoot.height >= 48
                })
                val actionBounds = listOf(talk.boundsInRoot, send.boundsInRoot)
                if (dockBounds == null) dockBounds = actionBounds
                assertEquals("$caption voice buttons moved", dockBounds, actionBounds)
                val workspace = when (page) {
                    0 -> activity.getString(R.string.stick_description)
                    1 -> activity.getString(R.string.pad_description)
                    2 -> activity.getString(R.string.mouse)
                    else -> activity.getString(R.string.language_title)
                }
                val area = visibleLabel(workspace, page)
                val brand = visibleLabel("ButtonPoint", page)
                assertTrue("$caption page=$page tab row must follow the connection header", nav.all {
                    it.boundsInRoot.top >= brand.boundsInRoot.bottom &&
                        it.boundsInRoot.bottom <= area.boundsInRoot.top + .5f
                })
                if (page < 2) {
                    val keys = clickKeys.map { visibleLabel(activity.getString(it), page).boundsInRoot }
                    assertTrue("$caption page=$page click keys must sit above the voice dock", keys.all {
                        it.width >= 48 && it.height >= 48 && it.bottom <= talk.boundsInRoot.top
                    })
                    assertTrue("$caption page=$page click key order", keys.zipWithNext().all { (left, right) ->
                        left.right <= right.left
                    })
                    if (clickBounds == null) clickBounds = keys
                    assertEquals("$caption pointer click row moved", clickBounds, keys)
                }
                if (page == 0) {
                    val shortcutBounds = shortcuts.map { visibleLabel(activity.getString(it), page).boundsInRoot }
                    assertTrue("$caption clipped or misplaced shortcut", shortcutBounds.all {
                        it.height >= 48 && it.width >= 48 && it.bottom <= area.boundsInRoot.top
                    })
                    assertEquals("$caption uneven home shortcut heights", 1, shortcutBounds.map { it.height }.distinct().size)
                }
                if (locale == "zh-rCN" && width == 360 && scale == 1f && page < 2) {
                    captureLayout(root as View, if (page == 0) "direction" else "touchpad")
                }
                println("$caption page=$page area=${area.boundsInRoot} talk=${talk.boundsInRoot} send=${send.boundsInRoot}")
            }
            if (checkSettings) {
                val language = visibleLabel(activity.getString(R.string.language_system), 3)
                assertTrue(language.config[SemanticsActions.OnClick].action!!.invoke())
                frame()
                for (resource in listOf(R.string.language_system, R.string.language_zh, R.string.language_en)) {
                    val option = SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.RadioButton) and
                        hasText(activity.getString(resource))
                    compose.onNode(option).assertIsDisplayed()
                }
                compose.onNode(
                    SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.RadioButton) and
                        hasText(activity.getString(R.string.language_system))
                ).performClick()
                frame()
            }
            if (width == 320 && scale == 2f) {
                val scroller = nodes().single { it.config.contains(SemanticsActions.ScrollBy) }
                fun centerControl(predicate: (SemanticsNode) -> Boolean): SemanticsNode {
                    val control = nodes().single(predicate)
                    val distance = control.positionInRoot.y + control.size.height / 2f - scroller.boundsInRoot.center.y
                    scroller.config[SemanticsActions.ScrollBy].action!!.invoke(0f, distance)
                    repeat(8) { frame() }
                    return nodes().single(predicate)
                }
                val soundSwitch = centerControl {
                    activity.getString(R.string.key_sounds) in it.labels() &&
                        it.config.contains(SemanticsProperties.ToggleableState)
                }
                if (soundSwitch.config[SemanticsProperties.ToggleableState] == androidx.compose.ui.state.ToggleableState.Off) {
                    soundSwitch.config[SemanticsActions.OnClick].action!!.invoke()
                    frame()
                }
                for (resource in listOf(R.string.feedback_strength, R.string.feedback_volume)) {
                    val label = activity.getString(resource)
                    fun matches(node: SemanticsNode) = label in node.labels() &&
                        node.config.contains(SemanticsProperties.ProgressBarRangeInfo)
                    val bounds = centerControl(::matches).boundsInRoot
                    // Tap opposite ends, just inside the upper and lower edges of a 48 dp target.
                    for ((level, offset) in listOf(1 to 0f, 5 to -23.5f, 1 to 23.5f)) {
                        val x = if (level == 1) bounds.left + 12f else bounds.right - 12f
                        val y = bounds.center.y + offset
                        val time = SystemClock.uptimeMillis()
                        for (action in listOf(MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP)) {
                            val event = MotionEvent.obtain(time, time, action, x, y, 0).apply {
                                source = android.view.InputDevice.SOURCE_TOUCHSCREEN
                            }
                            try { (root as View).dispatchTouchEvent(event) } finally { event.recycle() }
                        }
                        frame()
                        val current = nodes().single(::matches).config[SemanticsProperties.ProgressBarRangeInfo].current
                        assertEquals("$caption $label bounds=$bounds at $offset dp", level.toFloat(), current, .001f)
                    }
                }
            }
            if (checkSettings) {
                activity.onStatus("connecting")
                frame()
                val notificationLabel = activity.getString(R.string.notification_settings)
                if (notificationsAllowed) assertTrue(nodes().none { notificationLabel in it.labels() })
                else assertTrue(visibleLabel(notificationLabel, 3).boundsInRoot.height >= 48)
                val scroller = nodes().single { it.config.contains(SemanticsActions.ScrollBy) }
                assertTrue(scroller.config[SemanticsActions.ScrollBy].action!!.invoke(0f, 5000f))
                repeat(8) { frame() }
                fun setSwitch(resource: Int, enabled: Boolean) {
                    val label = activity.getString(resource)
                    fun checked(node: SemanticsNode) = node.config[SemanticsProperties.ToggleableState] ==
                        androidx.compose.ui.state.ToggleableState.On
                    val toggle = visibleLabel(label, 3)
                    if (checked(toggle) != enabled) {
                        assertTrue(toggle.config[SemanticsActions.OnClick].action!!.invoke())
                        frame()
                    }
                    assertEquals(enabled, checked(visibleLabel(label, 3)))
                }
                val prefs = activity.getSharedPreferences("targets", android.content.Context.MODE_PRIVATE)
                fun slider(label: Int) = nodes().single {
                    activity.getString(label) in it.config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() &&
                        it.config.contains(SemanticsProperties.ProgressBarRangeInfo)
                }
                val initialLevel = if (oldStrength == "LIGHT") 1 else 5
                for ((resource, expected) in listOf(R.string.feedback_strength to initialLevel, R.string.feedback_volume to 5)) {
                    val initial = slider(resource)
                    val range = initial.config[SemanticsProperties.ProgressBarRangeInfo]
                    assertEquals(1f..5f, range.range)
                    assertEquals(3, range.steps)
                    assertEquals(expected.toFloat(), range.current, .001f)
                    assertTrue(initial.boundsInRoot.width >= width - 40)
                }
                for (haptics in listOf(false, true)) for (sounds in listOf(false, true)) {
                    setSwitch(R.string.key_haptics, haptics)
                    setSwitch(R.string.key_sounds, sounds)
                    assertEquals(!haptics, slider(R.string.feedback_strength).config.contains(SemanticsProperties.Disabled))
                    assertEquals(!sounds, slider(R.string.feedback_volume).config.contains(SemanticsProperties.Disabled))
                    assertEquals(haptics, prefs.getBoolean("keyHaptics", true))
                    assertEquals(sounds, prefs.getBoolean("keySounds", false))
                }
                // Cross both endpoints and skip intermediate levels, as an accessibility slider can.
                for ((position, hapticLevel) in listOf(3, 5, 1, 4, 2).withIndex()) {
                    val previousSound = slider(R.string.feedback_volume).config[SemanticsProperties.ProgressBarRangeInfo].current
                    fun setLevel(resource: Int, level: Int) {
                        assertTrue(slider(resource).config[SemanticsActions.SetProgress].action!!.invoke(level.toFloat()))
                        frame()
                        val updated = slider(resource).config
                        assertEquals(level.toFloat(), updated[SemanticsProperties.ProgressBarRangeInfo].current, .001f)
                        assertEquals("$level / 5", updated[SemanticsProperties.StateDescription])
                    }
                    setLevel(R.string.feedback_strength, hapticLevel)
                    assertEquals(previousSound, slider(R.string.feedback_volume).config[SemanticsProperties.ProgressBarRangeInfo].current, .001f)
                    val soundLevel = listOf(2, 4, 5, 1, 3)[position]
                    setLevel(R.string.feedback_volume, soundLevel)
                    assertEquals(hapticLevel.toFloat(), slider(R.string.feedback_strength).config[SemanticsProperties.ProgressBarRangeInfo].current, .001f)
                    assertEquals(FeedbackStrength.entries[hapticLevel - 1].name, prefs.getString("feedbackStrength", null))
                    assertEquals(soundLevel, prefs.getInt("keySoundLevel", -1))
                }
            }
        } finally {
            controller.pause().stop().destroy()
            service.destroy()
        }
    }

    private fun captureLayout(view: View, name: String) {
        val folder = File("build/reports/layout-visual").apply { mkdirs() }
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        try {
            view.draw(Canvas(bitmap))
            File(folder, "zh-$name.png").outputStream().use {
                check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it))
            }
        } finally {
            bitmap.recycle()
        }
    }
}
