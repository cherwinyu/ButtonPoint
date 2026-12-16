"""Qt-gated tests for qt_settings_app.py (XRBM-030): ButtonMappingModel,
SettingsController, and an offscreen load of the real main.qml. Every test
class here self-skips with an explicit reason if PySide6-Essentials is not
installed - same "skip with reason, never silently pass" convention as
tests/windows/test_windows_only.py, except gated on PySide6 availability
rather than the host OS, since these are meant to run for REAL wherever Qt
is actually installed (including the real Windows CI runner, now that
PySide6-Essentials is a pinned requirement - see requirements.txt).

No real Windows device or real BLE/HID/audio hardware is ever touched here:
bridge_launcher.launch_bridge()/shell_targets.open_external_target() are
monkeypatched exactly like tests/test_bridge_launcher.py and
tests/test_shell_targets.py already do at their own layer. Real, disposable
CHILD PROCESSES are deliberately spawned by some tests below (XRBM-035
RETRY 1): DiagnosticsController's real BLE candidate check now runs its
discovery in a genuinely separate OS process (see windows_diagnostics.py's
"-- BLE candidate --" section) - this file's own shutdown/probe tests
exercise that real process boundary rather than mocking it away, since the
whole point of that design is a real, OS-confirmed hard bound this project
cannot prove any other way.
"""

import copy
import json
import logging
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP, run_isolated_probe, without_mouse_status_disk_writes

from motedeck import (
    app_profiles,
    audio_output,
    bridge_control_windows,
    bridge_launcher,
    bridge_runtime_status,
    config,
    device_catalog,
    frida_compat,
    hotkey,
    interception_driver_install,
    key_detection_bridge,
    key_mapping,
    product_identity,
    qt_settings_app,
    remote_layout,
    settings_ui,
    shell_targets,
    single_instance,
    vb_cable_bundle,
    windows_diagnostics,
    winuhid_driver_install,
)


def _has_pyside6() -> bool:
    try:
        import PySide6.QtCore  # noqa: F401
    except ImportError:
        return False
    return True


_HAS_PYSIDE6 = _has_pyside6()

if _HAS_PYSIDE6:
    # Must be set before any QGuiApplication is constructed anywhere in this
    # process - a real display server/compositor is neither available nor
    # wanted in a test run (matches how this task's own isolated-venv
    # screenshot step invokes the same app code). ``qt_settings_app`` itself
    # is already imported unconditionally above (importing it never
    # requires PySide6 - only actually calling ``_load_qt_classes()``/
    # constructing a QGuiApplication does, both of which only happen later,
    # inside test methods, after this env var is already set).
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    # Every test below that needs to drive a real QQmlApplicationEngine/QML
    # window (load, click, type, render) does so inside an isolated
    # subprocess - see _QML_LOAD_PROBE_SCRIPT/_DIRECT_AUTO_SAVE_PROBE_SCRIPT/
    # _CONTRAST_PROBE_SCRIPT below for why: QQuickStyle is a process-global,
    # set-once setting, and separately, multiple QQmlApplicationEngine
    # instances loading Qt Quick Controls QML within one process turned out
    # to conflict over other internal per-style singletons too (both
    # reproduced empirically while writing these tests). This module's own
    # process therefore never needs to import PySide6's GUI/QML/Test
    # classes directly - only ``qt_settings_app`` itself, for the
    # ButtonMappingModel/SettingsController unit tests above, which never
    # construct a QQmlApplicationEngine at all.


_SKIP_REASON = "PySide6-Essentials not installed - Qt settings UI not verified here"

_test_qapplication = None


def setUpModule():
    global _test_qapplication
    if _HAS_PYSIDE6:
        from PySide6.QtWidgets import QApplication
        existing = QApplication.instance()
        if existing is not None and not isinstance(existing, QApplication):
            raise RuntimeError("Qt tests require QApplication, not a pre-existing QCoreApplication")
        # One real Widgets-capable application throughout the process. Never
        # destroy/recreate it between methods or downgrade it to QCoreApplication.
        _test_qapplication = existing or QApplication([])

def tearDownModule():
    pass


class DiagnosticsThreadLifecycleAtExitTests(unittest.TestCase):
    """Pure-Python coverage of the diagnostics worker-thread registry and
    its atexit join hook - deliberately NOT gated on PySide6 (importing
    ``qt_settings_app`` never requires it), since none of this touches Qt at
    all. XRBM-031 RETRY 1 item 6: proves the atexit hook is a genuinely
    BOUNDED, best-effort courtesy - never a guarantee every tracked thread
    has actually stopped - matching the corrected module docstring.
    """

    def test_join_at_exit_is_bounded_and_returns_even_if_a_thread_never_finishes(self):
        blocker = threading.Event()
        thread = threading.Thread(target=blocker.wait, daemon=True)
        qt_settings_app._remember_diagnostics_thread(thread)
        thread.start()
        try:
            # A tiny timeout (not the real 2.0s default) keeps this test
            # fast without weakening the production default anywhere.
            with mock.patch.object(
                qt_settings_app, "_DIAGNOSTICS_THREAD_JOIN_TIMEOUT_SECONDS", 0.05
            ):
                started = time.monotonic()
                qt_settings_app._join_diagnostics_threads_at_exit()
                elapsed = time.monotonic() - started
            # The hook must return promptly - it must never block on a
            # thread that simply never finishes.
            self.assertLess(elapsed, 2.0)
            # The thread is genuinely still alive - the join was bounded,
            # not a guarantee of completion, exactly as documented.
            self.assertTrue(thread.is_alive())
        finally:
            blocker.set()
            thread.join(timeout=5.0)
            qt_settings_app._forget_diagnostics_thread(thread)

    def test_join_at_exit_actually_joins_a_thread_that_finishes_in_time(self):
        release_event = threading.Event()
        thread = threading.Thread(target=release_event.wait, daemon=True)
        qt_settings_app._remember_diagnostics_thread(thread)
        thread.start()
        release_event.set()
        try:
            qt_settings_app._join_diagnostics_threads_at_exit()
            self.assertFalse(thread.is_alive())
        finally:
            qt_settings_app._forget_diagnostics_thread(thread)

    def test_diagnostics_worker_thread_is_created_as_a_daemon_thread(self):
        # The actual safety property against a process-exit hang: the real
        # production code's own diagnostics-worker Thread() construction
        # must pass daemon=True, so CPython itself never waits for it at
        # interpreter shutdown regardless of what the best-effort atexit
        # join above managed to join in time. A static source check (no
        # PySide6 needed) rather than constructing a real DiagnosticsController.
        # (The controller code was mechanically split into
        # qt_settings_diagnostics_panel, which now owns the Thread()
        # construction sites. That module imports PySide6 via
        # qt_settings_qml_tokens, so source-check its file via a shell
        # module object instead of importing it.)
        import types
        from tests.source_contract import source_text

        panel = types.ModuleType("motedeck.qt_settings_diagnostics_panel")
        source = source_text(panel)
        self.assertIn('threading.Thread(target=_run_in_background, daemon=True)', source)

    def test_full_exit_budget_covers_background_cleanup_bridge_stop_and_margin(self):
        minimum = (
            qt_settings_app._SETTINGS_BACKGROUND_JOIN_TIMEOUT_SECONDS
            + bridge_control_windows.DEFAULT_EXIT_TIMEOUT_SECONDS
            + 1.0
        )
        self.assertGreaterEqual(
            qt_settings_app._APPLICATION_EXIT_WAIT_TIMEOUT_SECONDS,
            minimum,
        )


class DiagnosticsShutdownOrderingTests(unittest.TestCase):
    """XRBM-031 RETRY 2: an independent review found that the previous fix
    registered ``_join_diagnostics_threads_at_exit`` and
    ``_release_qt_classes_cache`` as two SEPARATE ``atexit`` callbacks -
    since ``atexit`` runs registered functions in LIFO order, the
    second-registered function (cache release) actually ran FIRST at real
    process exit, the reverse of what the module docstring claimed. These
    tests are deliberately NOT gated on PySide6 (none of this touches Qt -
    the functions under test are pure Python, and are exercised here via
    mocks standing in for the real join/cache-release steps).
    """

    def tearDown(self):
        # Defensive: no test below should leave this set, but clear it
        # unconditionally so a failure here never leaks into a later test
        # in the same process (this is process-global, persistent state).
        qt_settings_app._diagnostics_shutdown_event.clear()

    def test_module_registers_exactly_one_atexit_shutdown_hook(self):
        # Guards against silently reintroducing the two-separate-
        # registrations bug this RETRY fixes: an AST-level count of actual
        # atexit.register(...) CALL expressions (not a naive substring
        # count, which would also match this module's own docstring prose
        # explaining why there is only one) - introspecting the real source
        # rather than CPython's private atexit internals.
        import ast
        from tests.source_contract import source_text

        source = source_text(qt_settings_app)
        tree = ast.parse(source)
        register_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "register"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "atexit"
        ]
        self.assertEqual(len(register_calls), 1)
        (call,) = register_calls
        self.assertEqual(call.args[0].id, "_shutdown_qt_settings_app_at_exit")

    def test_shutdown_at_exit_runs_flag_then_join_then_release_cache_in_order(self):
        calls = []
        with mock.patch.object(
            qt_settings_app,
            "_begin_diagnostics_shutdown",
            side_effect=lambda: calls.append("begin_shutdown"),
        ):
            with mock.patch.object(
                qt_settings_app,
                "_join_diagnostics_threads_at_exit",
                side_effect=lambda: calls.append("join"),
            ):
                with mock.patch.object(
                    qt_settings_app,
                    "_release_qt_classes_cache",
                    side_effect=lambda: calls.append("release_cache"),
                ):
                    qt_settings_app._shutdown_qt_settings_app_at_exit()
        self.assertEqual(calls, ["begin_shutdown", "join", "release_cache"])

    def test_begin_diagnostics_shutdown_sets_the_event(self):
        self.assertFalse(qt_settings_app._diagnostics_shutdown_event.is_set())
        qt_settings_app._begin_diagnostics_shutdown()
        self.assertTrue(qt_settings_app._diagnostics_shutdown_event.is_set())

    def test_join_diagnostics_threads_at_exit_never_touches_the_shutdown_event(self):
        # Kept orthogonal on purpose (see _join_diagnostics_threads_at_exit's
        # docstring) so RETRY 1's own tests, which call this function
        # directly without expecting a global side effect, keep working.
        self.assertFalse(qt_settings_app._diagnostics_shutdown_event.is_set())
        qt_settings_app._join_diagnostics_threads_at_exit()
        self.assertFalse(qt_settings_app._diagnostics_shutdown_event.is_set())


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class ButtonMappingModelTests(unittest.TestCase):
    def setUp(self):
        self.Model = qt_settings_app._load_qt_classes()["ButtonMappingModel"]

    def test_row_count_is_thirteen(self):
        model = self.Model()
        self.assertEqual(model.rowCount(), 13)

    def test_role_names_cover_every_expected_role(self):
        model = self.Model()
        role_names = {value.data().decode() for value in model.roleNames().values()}
        for expected in (
            "buttonId", "displayName", "hidUsage", "actionText", "isMic",
            "doubleClickText", "longPressText",
            "isSelected", "hotspotX", "hotspotY", "hotspotWidth",
            "hotspotHeight", "isVoice", "injectMode",
        ):
            self.assertIn(expected, role_names)

    def test_data_matches_remote_layout_for_the_ok_button(self):
        model = self.Model()
        index = model.index(model.index_of("ok"), 0)
        self.assertEqual(model.data(index, model.ButtonIdRole), "ok")
        self.assertEqual(
            model.data(index, model.DisplayNameRole),
            remote_layout.BUTTON_DISPLAY_NAMES["ok"],
        )
        self.assertEqual(
            model.data(index, model.HidUsageRole), remote_layout.hid_usage_display("ok")
        )
        self.assertFalse(model.data(index, model.IsMicRole))

    def test_hotspot_geometry_matches_remote_layout_for_mic(self):
        model = self.Model()
        index = model.index(model.index_of("mic"), 0)
        hotspot = remote_layout.hotspot_for("mic")
        self.assertEqual(model.data(index, model.XRole), hotspot.x)
        self.assertEqual(model.data(index, model.YRole), hotspot.y)
        self.assertEqual(model.data(index, model.WidthRole), hotspot.width)
        self.assertEqual(model.data(index, model.HeightRole), hotspot.height)
        self.assertTrue(model.data(index, model.IsVoiceRole))

    def test_mic_row_uses_the_loaded_mapping(self):
        model = self.Model()
        model.load_display_map({"mic": "Escape"})
        index = model.index(model.index_of("mic"), 0)
        self.assertTrue(model.data(index, model.IsMicRole))
        self.assertEqual(model.data(index, model.ActionTextRole), "Escape")

    def test_set_action_text_at_updates_a_non_mic_row(self):
        model = self.Model()
        row = model.index_of("power")
        model.setActionTextAt(row, "escape")
        index = model.index(row, 0)
        self.assertEqual(model.data(index, model.ActionTextRole), "Esc")

    def test_mapping_edited_emits_only_when_an_action_really_changes(self):
        model = self.Model()
        changes = []
        model.mappingEdited.connect(lambda: changes.append(True))
        row = model.index_of("power")

        model.setActionTextAt(row, "escape")
        model.setActionTextAt(row, "escape")
        model.setSecondaryActionTextAt(row, "double_click", "f5")
        model.setSecondaryActionTextAt(row, "double_click", "f5")

        self.assertEqual(len(changes), 2)

    def test_set_action_text_at_updates_the_mic_row(self):
        model = self.Model()
        row = model.index_of("mic")
        model.setActionTextAt(row, "方向上")
        index = model.index(row, 0)
        self.assertEqual(model.data(index, model.ActionTextRole), "方向上")

    def test_secondary_action_text_can_be_set_and_round_tripped(self):
        model = self.Model()
        row = model.index_of("power")
        model.setSecondaryActionTextAt(row, "double_click", "f5")
        model.setSecondaryActionTextAt(row, "long_press", "系统音量 +")
        index = model.index(row, 0)
        self.assertEqual(model.data(index, model.DoubleClickTextRole), "F5")
        self.assertEqual(model.data(index, model.LongPressTextRole), "系统音量 +")
        self.assertEqual(
            model.to_secondary_display_map()["power"],
            {"double_click": "f5", "long_press": "系统音量 +"},
        )

    def test_mic_secondary_action_can_be_set_and_round_tripped(self):
        model = self.Model()
        row = model.index_of("mic")
        model.setSecondaryActionTextAt(row, "double_click", "Escape")
        self.assertEqual(
            model.to_secondary_display_map()["mic"]["double_click"],
            "Escape",
        )

    def test_display_note_can_be_set_and_round_tripped(self):
        model = self.Model()
        row = model.index_of("power")
        model.setDisplayNoteAt(row, "single_click", "  关机  ")
        index = model.index(row, 0)
        self.assertEqual(model.data(index, model.SingleNoteRole), "关机")
        self.assertEqual(
            model.to_display_note_map(),
            {"power": {"single_click": "关机"}},
        )

    def test_to_display_map_round_trips_all_physical_buttons(self):
        model = self.Model()
        model.load_display_map({"power": "escape", "up": "up", "mic": "Escape"})
        result = model.to_display_map()
        self.assertEqual(result["power"], "escape")
        self.assertEqual(result["up"], "up")
        self.assertEqual(result["mic"], "Escape")

    def test_unconfigured_secondary_actions_have_an_explicit_display_value(self):
        model = self.Model()
        model.load_display_map({"power": "escape"})
        index = model.index(model.index_of("power"), 0)
        self.assertEqual(
            model.data(index, model.DoubleClickTextRole),
            settings_ui.SECONDARY_UNCONFIGURED_DISPLAY,
        )
        self.assertEqual(
            model.data(index, model.LongPressTextRole),
            settings_ui.SECONDARY_UNCONFIGURED_DISPLAY,
        )
        self.assertEqual(
            model.to_secondary_display_map()["power"],
            {"double_click": "", "long_press": ""},
        )

    def test_load_display_map_updates_rows_without_resetting_or_losing_selection(self):
        model = self.Model()
        resets = []
        changes = []
        model.modelReset.connect(lambda: resets.append(True))
        model.dataChanged.connect(
            lambda first, last, roles: changes.append(
                (first.row(), last.row(), tuple(roles))
            )
        )
        model.set_selected_button("power")

        model.load_display_map(
            {"power": "Escape", "mic": "按住说话"},
            {"power": {"double_click": "Return", "long_press": ""}},
            {"power": {"single_click": "关机"}},
        )

        self.assertEqual(resets, [])
        self.assertTrue(changes)
        self.assertEqual(model.selected_button_id(), "power")
        power = model.index(model.index_of("power"), 0)
        self.assertTrue(model.data(power, model.IsSelectedRole))
        self.assertEqual(model.data(power, model.ActionTextRole), "Escape")
        self.assertEqual(model.data(power, model.DoubleClickTextRole), "Return")
        self.assertEqual(model.data(power, model.SingleNoteRole), "关机")

    def test_selecting_a_button_flags_only_that_row_as_selected(self):
        model = self.Model()
        self.assertEqual(model.selected_button_id(), "ok")
        model.set_selected_button("power")
        self.assertEqual(model.selected_button_id(), "power")
        power_index = model.index(model.index_of("power"), 0)
        ok_index = model.index(model.index_of("ok"), 0)
        self.assertTrue(model.data(power_index, model.IsSelectedRole))
        self.assertFalse(model.data(ok_index, model.IsSelectedRole))

    def test_index_of_button_slot_matches_the_plain_python_helper(self):
        model = self.Model()
        self.assertEqual(model.indexOfButton("tv"), model.index_of("tv"))

    def test_index_of_button_returns_negative_one_for_unknown_id(self):
        model = self.Model()
        self.assertEqual(model.indexOfButton("does_not_exist"), -1)

    def test_inject_mode_role_defaults_to_sendinput_for_every_button(self):
        model = self.Model()
        index = model.index(model.index_of("power"), 0)
        self.assertEqual(
            model.data(index, model.InjectModeRole),
            key_mapping.DEFAULT_INJECT_MODE,
        )
        self.assertEqual(model.inject_mode_for("power"), "sendinput")
        self.assertEqual(set(model.to_inject_mode_map().values()), {"sendinput"})

    def test_set_inject_mode_at_updates_the_role_and_signals_only_on_change(self):
        model = self.Model()
        changes = []
        model.mappingEdited.connect(lambda: changes.append(True))
        row = model.index_of("power")

        model.setInjectModeAt(row, "winuhid")
        model.setInjectModeAt(row, "winuhid")

        index = model.index(row, 0)
        self.assertEqual(model.data(index, model.InjectModeRole), "winuhid")
        self.assertEqual(model.to_inject_mode_map()["power"], "winuhid")
        self.assertEqual(len(changes), 1)

    def test_set_inject_mode_at_ignores_an_out_of_range_row(self):
        model = self.Model()
        model.setInjectModeAt(999, "winuhid")
        self.assertEqual(set(model.to_inject_mode_map().values()), {"sendinput"})

    def test_load_inject_modes_normalizes_persisted_backends(self):
        model = self.Model()
        model.load_inject_modes({"power": "interception", "up": "bogus"})
        power = model.index(model.index_of("power"), 0)
        up = model.index(model.index_of("up"), 0)
        # A mapping saved by an older release still stored "interception";
        # that driver still exists, so the saved choice is preserved.
        self.assertEqual(model.data(power, model.InjectModeRole), "interception")
        self.assertEqual(model.data(up, model.InjectModeRole), "sendinput")
        self.assertEqual(model.inject_mode_for("up"), "sendinput")


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class SettingsControllerTests(unittest.TestCase):
    def setUp(self):
        classes = qt_settings_app._load_qt_classes()
        self.Model = classes["ButtonMappingModel"]
        self.Controller = classes["SettingsController"]
        self.Qt = classes["Qt"]
        self._controllers = []
        self._tmpdir = tempfile.TemporaryDirectory()
        from PySide6.QtCore import QStandardPaths
        self._desktop = Path(self._tmpdir.name) / "redirected-desktop"
        self._desktop.mkdir()
        real_location = QStandardPaths.writableLocation
        desktop_patch = mock.patch.object(
            QStandardPaths, "writableLocation",
            side_effect=lambda kind: str(self._desktop) if kind == QStandardPaths.DesktopLocation
            else real_location(kind),
        )
        desktop_patch.start()
        self.addCleanup(desktop_patch.stop)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "LOCALAPPDATA": self._tmpdir.name,
                "RC003_DISABLE_LIVE_INPUT": "1",
            },
        )
        self._env_patch.start()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=False,
        )
        self._bridge_status_patch.start()
        # Exercise real request files against a simulated logon session.
        self.enterContext(mock.patch.object(
            qt_settings_app.single_instance, "current_process_session_id",
            return_value=7,
        ))
        consume_exit = single_instance.consume_and_acknowledge_application_exit_request
        self.enterContext(mock.patch.object(
            single_instance, "consume_and_acknowledge_application_exit_request",
            side_effect=lambda root: consume_exit(root, session_id=7),
        ))
        self._startup_state_patch = mock.patch.object(
            qt_settings_app.startup_windows,
            "read_startup_state",
            return_value=qt_settings_app.startup_windows.StartupState(False),
        )
        self._startup_state_mock = self._startup_state_patch.start()
        self._startup_rebind_patch = mock.patch.object(
            qt_settings_app.startup_windows,
            "rebind_owned_frozen_startup",
            return_value=qt_settings_app.startup_windows.StartupState(False),
        )
        self._startup_rebind_mock = self._startup_rebind_patch.start()
        qt_settings_app._vb_cable_test_active_event.clear()
        qt_settings_app._driver_action_active_event.clear()

    def tearDown(self):
        qt_settings_app._vb_cable_test_active_event.clear()
        qt_settings_app._driver_action_active_event.clear()
        for controller in reversed(self._controllers):
            controller._mapping_auto_save_timer.stop()
            controller._mapping_auto_save_scheduled = False
            self.Controller.shutdownBackgroundTasks(controller)
        self._startup_rebind_patch.stop()
        self._startup_state_patch.stop()
        self._bridge_status_patch.stop()
        logger = logging.getLogger(qt_settings_app.logging_setup.LOGGER_NAME)
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)
        qt_settings_app.logging_setup._configured = False
        self._env_patch.stop()
        self._tmpdir.cleanup()

    def _new_controller(self, *args, **kwargs):
        controller = self.Controller(*args, **kwargs)
        self._controllers.append(controller)
        return controller

    def test_vokie_link_loss_preserves_saved_order_and_bindings(self):
        controller, model = self._make_controller()
        modes = [
            {"id": "vokie-quick-note", "name": "Note", "hotkey": "ctrl+f7"},
            {"id": "vokie-translate", "name": "Translate", "hotkey": "ctrl+f8"},
        ]
        controller._on_vokie_modes_received(modes)
        data = config.add_voice_key_config(controller._config)
        rows = config.voice_key_configs(data)
        slot = next(row["id"] for row in rows if row["plugin_mode"] == "vokie-quick-note")
        data = config.update_voice_key_config(data, slot, name="My Note", gain_steps=2)
        data = config.move_voice_key_config(data, slot, 1)
        self.assertTrue(controller._save_voice_config_data(data))
        root = controller._config_root
        path = config.config_path(root)
        binding_path = config.key_bindings_path(root)
        bindings = config.load_key_bindings(binding_path)
        bindings["bindings"]["mic"] = key_mapping.voice_action_for_slot(slot).to_dict()
        config.save_key_bindings(binding_path, bindings)
        expected = config.voice_key_configs(config.load_config(path))
        before = binding_path.read_bytes()
        with mock.patch.object(model, "clear_voice_action") as clear:
            controller._on_vokie_plugin_disconnected()
            controller._on_vokie_modes_received(list(reversed(modes)))
            clear.assert_not_called()
        self.assertEqual(config.voice_key_configs(config.load_config(path)), expected)
        self.assertEqual(binding_path.read_bytes(), before)
        self.assertEqual(config.voice_key_config(config.load_config(path), slot)["name"], "My Note")
        controller.disconnectVoicePlugin()
        self.assertIsNone(config.voice_key_config(config.load_config(path), slot))

    def test_vokie_reconnect_does_not_reassign_a_retired_modes_binding(self):
        controller, model = self._make_controller()
        controller._on_vokie_modes_received([
            {"id": "old", "name": "Old", "hotkey": "ctrl+f7"},
        ])
        slot = next(row["id"] for row in config.voice_key_configs(controller._config)
                    if row["plugin_mode"] == "old")
        with mock.patch.object(model, "clear_voice_action") as clear:
            controller._on_vokie_modes_received([
                {"id": "new", "name": "New", "hotkey": "ctrl+f7"},
            ])
        self.assertIsNone(config.voice_key_config(controller._config, slot))
        self.assertTrue(any(row["plugin_mode"] == "new"
                            for row in config.voice_key_configs(controller._config)))
        self.assertIn(slot, [call.args[0] for call in clear.call_args_list])

    def test_vokie_old_connection_finish_does_not_disconnect_replacement(self):
        controller, _ = self._make_controller()
        bridge = controller._vokie_bridge
        old, current = mock.Mock(), mock.Mock()
        bridge._connection = current
        bridge._state = qt_settings_app.vokie_bridge.STATE_CONNECTED
        with mock.patch.object(controller, "_release_voice_plugin_keys") as release:
            changed = mock.Mock()
            bridge.pluginDisconnected.connect(changed)
            bridge._finish_connection(old, True, "closed")
            changed.assert_not_called()
            self.assertIs(bridge._connection, current)
            self.assertTrue(bridge.connected())
            bridge._finish_connection(current, True, "closed")
            changed.assert_called_once()
            self.assertFalse(bridge.connected())
            release.assert_not_called()

    def _make_controller(self, *, selected_remote=False):
        model = self.Model()
        controller = self.Controller(
            model,
            background_task_runner=lambda target, _name: target(),
        )
        controllers = getattr(self, "_controllers", None)
        if controllers is not None:
            controllers.append(controller)
        if selected_remote:
            # Other device behavior tests represent a user-selected remote;
            # PnP matching itself has dedicated A/B isolation coverage.
            controller._config["remote_selection"] = {
                "schema": 1, "active": "a" * 64,
                "devices": [{"key": "a" * 64, "profile": "xiaomi-rc003"}],
            }
            selection_patch = mock.patch(
                "motedeck.remote_selection.selected_raw_path",
                side_effect=lambda paths, _key: qt_settings_app.raw_input_windows.hid_identity.select_single_device_path(paths),
            )
            selection_patch.start()
            self.addCleanup(selection_patch.stop)
        return controller, model

    def _wait_for_qt(self, app, predicate, message, timeout=1.0):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        app.processEvents()
        self.assertTrue(predicate(), message)

    def _continue_save_and_launch(self, controller):
        controller._continue_save_and_launch()

    def test_voice_continuation_settings_show_and_save_two_cycle_limit(self):
        controller, _ = self._make_controller()
        fields = {item["key"]: item for item in controller.voiceContinuationProfile()["fields"]}
        limit = fields["max_switches"]
        interval = fields["retry_interval_ms"]
        self.assertEqual((limit["value"], limit["minimum"], limit["maximum"]), (2, 0, 2))
        self.assertEqual((interval["value"], interval["minimum"]), (150, 150))
        self.assertEqual(controller.saveVoiceContinuationProfile({"max_switches": 0}), "")
        fields = {item["key"]: item for item in controller.voiceContinuationProfile()["fields"]}
        self.assertEqual(fields["max_switches"]["value"], 0)
        self.assertEqual(controller.saveVoiceContinuationProfile({"max_switches": 2}), "")
        fields = {item["key"]: item for item in controller.voiceContinuationProfile()["fields"]}
        self.assertEqual(fields["max_switches"]["value"], 2)

    def test_quick_setup_waits_for_matching_remote_delivery_and_confirmation(self):
        from motedeck import voice_setup_verification as verification

        controller, _ = self._make_controller(selected_remote=True)
        self.assertTrue(controller.createWetypeVoiceKey("rctrl"))
        controller._config["output_endpoint_name"] = "CABLE Input (VB-Audio Virtual Cable)"
        controller._bridge_running = True
        slot = controller._quick_setup_voice_key_entry(qt_settings_app.WETYPE_VOICE_KEY_NAME)["id"]
        runtime = qt_settings_app.bridge_runtime_status
        def publish(stage, started=101.0, observed_slot=slot):
            runtime.publish_status(
                controller._config_root, runtime.BridgeConnectionState.CONNECTED, pid=121,
                identity=controller._current_runtime_identity,
                voice_active_slot=observed_slot,
                voice_setup_observation=verification.Observation(started, observed_slot, stage),
            )

        publish(verification.AUDIO_DELIVERED, started=99.0)
        with mock.patch.object(qt_settings_app.time, "monotonic", return_value=100.0):
            controller.startVoiceSetupVerification()
            controller.confirmVoiceSetupVerification()
        self.assertEqual(controller.voiceSetupVerificationState, verification.WAITING)
        with mock.patch.object(qt_settings_app.time, "monotonic", return_value=102.0):
            publish(verification.HOTKEY_FAILED)
            controller.refreshVoiceSetupVerification()
            self.assertEqual(controller.voiceSetupVerificationState, verification.HOTKEY_FAILED)
            self.assertIn("热键发送失败", controller.voiceDiagnosticSummary())
            publish(verification.AUDIO_DELIVERED)
            controller.refreshVoiceSetupVerification()
            self.assertEqual(controller.voiceSetupVerificationState, verification.AUDIO_DELIVERED)
            self.assertIn("音频已送达，尚未确认出字", controller.voiceDiagnosticSummary())
            controller.confirmVoiceSetupVerification()
        self.assertEqual(controller.voiceSetupVerificationState, verification.CONFIRMED)
        controller.cancelVoiceSetupVerification()
        self.assertEqual(controller.voiceSetupVerificationState, verification.IDLE)

    @mock.patch("motedeck.taskbar_theme.taskbar_is_light", return_value=True)
    def test_desktop_behavior_defaults_to_tray_and_does_not_auto_start_bridge(self, _taskbar_is_light):
        controller, _model = self._make_controller()
        self.assertFalse(controller.launchAtLogin)
        self.assertFalse(controller.launchBridgeOnAppStart)
        self.assertFalse(controller.diagnosticTraceEnabled)
        self.assertEqual(controller.closeBehavior, "hide_to_tray")
        self.assertTrue(controller.brandIconSource.endswith("remote-mic.png"))
        self.assertEqual(controller.applicationVersion, qt_settings_app.__version__)
        self.assertEqual(
            controller.applicationPresentationLabel,
            qt_settings_app.product_identity.DISPLAY_NAME,
        )
        self.assertTrue(
            controller.trayIconSource.endswith("remote-mic-stopped.ico")
        )

    def test_per_button_inject_mode_round_trips_through_the_controller(self):
        controller, _model = self._make_controller()
        self.assertEqual(controller.buttonInjectMode("power"), "sendinput")
        options = {
            option["value"]: option for option in controller.injectModeOptions
        }
        self.assertEqual(set(options), {"sendinput", "winuhid", "interception"})
        self.assertTrue(options["sendinput"]["available"])
        for option in options.values():
            self.assertTrue(option["label"])
            self.assertIsInstance(option["reason"], str)
        self.assertIsInstance(controller.winuhidAvailable, bool)
        self.assertIsInstance(controller.winuhidUnavailableHint, str)
        self.assertIsInstance(controller.interceptionAvailable, bool)
        self.assertIsInstance(controller.interceptionUnavailableHint, str)

        controller.setButtonInjectMode("power", "winuhid")
        self.assertEqual(controller.buttonInjectMode("power"), "winuhid")
        # An unknown button id is ignored instead of raising.
        controller.setButtonInjectMode("does_not_exist", "winuhid")

    def test_winuhid_driver_install_slots_report_real_outcomes(self):
        controller, _model = self._make_controller()
        self.assertIsInstance(controller.winuhidInstallerAvailable, bool)

        with mock.patch.object(
            winuhid_driver_install, "install_driver", return_value=0
        ) as install:
            result = controller.installWinUHidDriver()
        install.assert_called_once_with()
        self.assertTrue(result["ok"])
        self.assertFalse(result["cancelled"])
        self.assertEqual(
            result["message"],
            "WinUHid 虚拟键盘驱动安装程序已成功结束。回到本页重新选择注入方式即可使用。",
        )

        # 3010 means "installed, reboot required", which must be said out loud.
        with mock.patch.object(
            winuhid_driver_install, "install_driver", return_value=3010
        ):
            result = controller.installWinUHidDriver()
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["message"],
            "WinUHid 虚拟键盘驱动安装程序已成功结束。请重启电脑，重启后回到本页重新选择注入方式。",
        )

        with mock.patch.object(
            winuhid_driver_install, "uninstall_driver", return_value=0
        ) as uninstall:
            result = controller.uninstallWinUHidDriver()
        uninstall.assert_called_once_with()
        self.assertTrue(result["ok"])

        # A declined UAC prompt installed nothing: neutral, still not "ok".
        with mock.patch.object(
            winuhid_driver_install,
            "install_driver",
            side_effect=winuhid_driver_install.DriverInstallCancelledError(
                "用户取消了 UAC 提升请求；未安装或卸载任何驱动。"
            ),
        ):
            result = controller.installWinUHidDriver()
        self.assertFalse(result["ok"])
        self.assertTrue(result["cancelled"])

        with mock.patch.object(
            winuhid_driver_install,
            "install_driver",
            side_effect=winuhid_driver_install.DriverInstallerError("驱动包不完整"),
        ):
            result = controller.installWinUHidDriver()
        self.assertFalse(result["ok"])
        self.assertFalse(result["cancelled"])
        self.assertIn("驱动包不完整", result["message"])

    def test_interception_driver_install_slots_report_real_outcomes(self):
        controller, _model = self._make_controller()
        self.assertIsInstance(controller.interceptionInstallerAvailable, bool)

        with mock.patch.object(
            interception_driver_install, "install_driver", return_value=0
        ) as install:
            result = controller.installInterceptionDriver()
        install.assert_called_once_with()
        self.assertTrue(result["ok"])
        self.assertFalse(result["cancelled"])

        with mock.patch.object(
            interception_driver_install, "install_driver", return_value=3010
        ):
            result = controller.installInterceptionDriver()
        self.assertTrue(result["ok"])
        self.assertIn("重启", result["message"])

        with mock.patch.object(
            interception_driver_install, "uninstall_driver", return_value=0
        ) as uninstall:
            result = controller.uninstallInterceptionDriver()
        uninstall.assert_called_once_with()
        self.assertTrue(result["ok"])

        with mock.patch.object(
            interception_driver_install,
            "install_driver",
            side_effect=interception_driver_install.DriverInstallCancelledError(
                "用户取消了 UAC 提升请求；未安装或卸载任何驱动。"
            ),
        ):
            result = controller.installInterceptionDriver()
        self.assertFalse(result["ok"])
        self.assertTrue(result["cancelled"])

        with mock.patch.object(
            interception_driver_install,
            "install_driver",
            side_effect=interception_driver_install.DriverInstallerError("驱动包不完整"),
        ):
            result = controller.installInterceptionDriver()
        self.assertFalse(result["ok"])
        self.assertFalse(result["cancelled"])
        self.assertIn("驱动包不完整", result["message"])

    @mock.patch("motedeck.taskbar_theme.taskbar_is_light", return_value=True)
    def test_tray_requires_connection_and_a_usable_selected_receiver(self, _taskbar_is_light):
        controller, _model = self._make_controller()
        controller._config["remote_selection"] = {
            "schema": 1,
            "active": "a" * 64,
            "devices": [
                {"key": "a" * 64, "profile": "xiaomi-rc003"}
            ],
        }
        controller.remoteSelectionChanged.emit()
        changes = []
        controller.trayStateChanged.connect(lambda: changes.append(True))
        controller._set_bridge_running(True)
        controller._set_bridge_connected(True)
        controller._set_bridge_input_states(
            bridge_runtime_status.BridgeRuntimeStatus(
                schema=bridge_runtime_status.SCHEMA_VERSION,
                state=bridge_runtime_status.BridgeConnectionState.CONNECTED,
                pid=os.getpid(),
                updated_at=time.time(),
                raw_input_state="ready",
                hid_tap_state="attached_waiting_for_hid_io",
                voice_key_physicalizer_state="ready",
            )
        )

        self.assertTrue(controller.buttonReceiverUsable)
        self.assertTrue(
            controller.trayIconSource.endswith("remote-mic-connected.ico")
        )
        self.assertIn(device_catalog.RC003_DISPLAY_NAME, controller.trayTooltip)
        self.assertIn("正常", controller.trayTooltip)

        controller._set_bridge_connected(False)
        self.assertTrue(controller.buttonReceiverUsable)
        # 未连接遥控器也按报错图标显示。
        self.assertTrue(
            controller.trayIconSource.endswith("remote-mic-stopped.ico")
        )
        self.assertIn("未连接", controller.trayTooltip)

        controller._set_bridge_connected(True)
        controller._set_bridge_input_states(
            bridge_runtime_status.BridgeRuntimeStatus(
                schema=bridge_runtime_status.SCHEMA_VERSION,
                state=bridge_runtime_status.BridgeConnectionState.CONNECTED,
                pid=os.getpid(),
                updated_at=time.time(),
                raw_input_state="ready",
                hid_tap_state="ready",
                voice_key_physicalizer_state="failed",
            )
        )
        self.assertFalse(controller.buttonReceiverUsable)
        # 按键接收异常同样归为未就绪，显示报错图标。
        self.assertTrue(
            controller.trayIconSource.endswith("remote-mic-error.ico")
        )
        self.assertIn("按键接收异常", controller.trayTooltip)
        controller._set_bridge_running(False)
        self.assertEqual(controller._tray_icon_state(), "off")
        self.assertTrue(controller.trayIconSource.endswith("remote-mic-stopped.ico"))
        self.assertGreaterEqual(len(changes), 5)

    def test_remote_battery_exposes_valid_level_and_clears_when_status_disappears(self):
        controller, _model = self._make_controller()
        changes = []
        controller.remoteBatteryChanged.connect(lambda: changes.append(True))

        controller._set_bridge_input_states(
            bridge_runtime_status.BridgeRuntimeStatus(
                schema=bridge_runtime_status.SCHEMA_VERSION,
                state=bridge_runtime_status.BridgeConnectionState.CONNECTED,
                pid=os.getpid(),
                updated_at=time.time(),
                battery_level=59,
            )
        )
        self.assertEqual(controller.remoteBatteryLevel, 59)

        controller._set_bridge_input_states(None)
        self.assertEqual(controller.remoteBatteryLevel, -1)
        self.assertEqual(len(changes), 2)

    def test_startup_rebind_runs_before_startup_state_read(self):
        calls = []
        self._startup_rebind_mock.side_effect = lambda: calls.append("rebind")
        self._startup_state_mock.side_effect = lambda: (
            calls.append("read")
            or qt_settings_app.startup_windows.StartupState(True)
        )

        controller, _model = self._make_controller()

        self.assertEqual(calls, ["rebind", "read"])
        self.assertTrue(controller.launchAtLogin)

    def test_desktop_behavior_changes_are_persisted_immediately(self):
        controller, _model = self._make_controller()
        controller.setLaunchBridgeOnAppStart(True)
        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "reload_in_process_bridge_settings",
            return_value=True,
        ) as reload_settings:
            controller.setDiagnosticTraceEnabled(True)
        controller.setCloseBehaviorIndex(1)

        official_root = Path(self._tmpdir.name) / "MoteDeck"
        self.assertNotEqual(controller._config_root, official_root)
        self.assertFalse(official_root.exists())
        saved = config.load_config(config.config_path(controller._config_root))
        self.assertTrue(saved["launch_bridge_on_app_start"])
        self.assertTrue(saved["diagnostic_trace_enabled"])
        self.assertEqual(saved["close_behavior"], "quit")
        reload_settings.assert_called_once_with()

    def test_taskbar_icon_choice_applies_and_persists_without_changing_close_behavior(self):
        from motedeck import taskbar_identity_windows
        controller, _ = self._make_controller()
        controller._settings_window_hwnd = 123
        self.assertFalse(controller.taskbarIconHidden)
        with mock.patch.object(taskbar_identity_windows, "set_window_taskbar_visibility", return_value=True) as apply:
            controller.setTaskbarIconHidden(True)
            self.assertTrue(controller.taskbarIconHidden)
            saved = config.load_config(config.config_path(controller._config_root))
            self.assertTrue(saved["taskbar_icon_hidden"])
            self.assertEqual(saved["close_behavior"], "hide_to_tray")
            controller.setTaskbarIconHidden(True)
            apply.assert_called_once_with(123, False)
            controller.setTaskbarIconHidden(False)
            self.assertFalse(controller.taskbarIconHidden)
            self.assertEqual(apply.call_args_list, [mock.call(123, False), mock.call(123, True)])
        self.assertFalse(config.load_config(config.config_path(controller._config_root))["taskbar_icon_hidden"])

    def test_taskbar_native_failure_does_not_save_or_change_choice(self):
        from motedeck import taskbar_identity_windows
        controller, _ = self._make_controller()
        with mock.patch.object(taskbar_identity_windows, "set_window_taskbar_visibility", return_value=False), \
                mock.patch.object(controller, "_persist_desktop_behavior") as save:
            controller.setTaskbarIconHidden(True)
        save.assert_not_called()
        self.assertFalse(controller.taskbarIconHidden)
        self.assertIn("无法更新任务栏图标", controller.errorMessage)

    def test_taskbar_save_failure_restores_native_visibility(self):
        from motedeck import taskbar_identity_windows
        controller, _ = self._make_controller()
        controller._settings_window_hwnd = 123
        with mock.patch.object(taskbar_identity_windows, "set_window_taskbar_visibility", return_value=True) as apply, \
                mock.patch.object(config, "save_config_and_load", side_effect=OSError("read only")):
            controller.setTaskbarIconHidden(True)
        self.assertEqual(apply.call_args_list, [mock.call(123, False), mock.call(123, True)])
        self.assertFalse(controller.taskbarIconHidden)
        self.assertIn("常规设置保存失败", controller.errorMessage)

    def test_taskbar_save_and_restore_failure_reports_incomplete_recovery(self):
        from motedeck import taskbar_identity_windows
        controller, _ = self._make_controller()
        with mock.patch.object(taskbar_identity_windows, "set_window_taskbar_visibility", side_effect=[True, False]), \
                mock.patch.object(config, "save_config_and_load", side_effect=OSError("read only")):
            controller.setTaskbarIconHidden(True)
        self.assertFalse(controller.taskbarIconHidden)
        self.assertIn("任务栏图标恢复未完成", controller.errorMessage)

    def test_taskbar_choice_does_not_touch_native_window_in_read_only_mode(self):
        from motedeck import taskbar_identity_windows
        controller, _ = self._make_controller()
        controller._configuration_issues = ["read only"]
        with mock.patch.object(taskbar_identity_windows, "set_window_taskbar_visibility") as apply:
            controller.setTaskbarIconHidden(True)
        apply.assert_not_called()
        self.assertFalse(controller.taskbarIconHidden)

    def test_launch_at_login_uses_the_scoped_windows_owner(self):
        controller, _model = self._make_controller()
        with mock.patch.object(
            qt_settings_app.startup_windows,
            "set_startup_enabled",
            return_value=qt_settings_app.startup_windows.StartupState(True),
        ) as setter:
            controller.setLaunchAtLogin(True)

        setter.assert_called_once_with(True)
        self.assertTrue(controller.launchAtLogin)
        self.assertFalse(controller.launchBridgeOnAppStart)

    def test_explicit_application_start_reuses_the_normal_bridge_start(self):
        controller, _model = self._make_controller()
        controller._start_bridge_requested = True
        calls = []
        controller.startBridge = lambda: calls.append(True)

        controller.startBridgeOnApplicationStart()

        self.assertEqual(calls, [True])
        self.assertFalse(controller.launchAtLogin)

    def test_selected_remote_autostarts_even_when_legacy_switches_are_off(self):
        from PySide6.QtCore import QTimer

        controller, _model = self._make_controller(selected_remote=True)
        mouse_root = Path(controller._config_root) / "mouse-control"
        mouse_root.mkdir(parents=True, exist_ok=True)
        (mouse_root / "mouse_control.json").write_text(
            '{"auto_start_with_app": false}', encoding="utf-8"
        )
        controller._settings_save_busy = True
        with (
            mock.patch.dict(os.environ, {"RC003_DISABLE_LIVE_INPUT": "0"}),
            mock.patch.object(QTimer, "singleShot") as schedule,
        ):
            controller.startBridgeOnApplicationStart()
            self.assertTrue(controller._automatic_bridge_start_pending)
            schedule.assert_not_called()
            controller._settings_save_busy = False
            controller._start_selected_bridge_if_ready()
            controller._start_selected_bridge_if_ready()
            schedule.assert_called_once_with(0, controller._start_bridge_process)

        self.assertFalse(controller._automatic_bridge_start_pending)
        self.assertEqual(controller.bridgeLaunchPhase, "starting")
        self.assertFalse(controller.launchBridgeOnAppStart)
        self.assertFalse(controller.launchAtLogin)

    def test_automatic_start_requires_selected_device_and_respects_isolation(self):
        controller, _model = self._make_controller()
        with (
            mock.patch.dict(os.environ, {"RC003_DISABLE_LIVE_INPUT": "0"}),
            mock.patch.object(controller, "_start_bridge") as start,
        ):
            controller.startBridgeOnApplicationStart()
            start.assert_not_called()

        controller, _model = self._make_controller(selected_remote=True)
        with mock.patch.dict(os.environ, {
            "RC003_DISABLE_LIVE_INPUT": "0",
            "REMOTE_MIC_ISOLATED_TEST": "1",
        }), mock.patch.object(controller, "_start_bridge") as start:
            controller.startBridgeOnApplicationStart()
            start.assert_not_called()

    def test_selecting_first_remote_queues_the_automatic_start(self):
        from PySide6.QtCore import QTimer

        controller, _model = self._make_controller(selected_remote=True)
        selection = controller._config["remote_selection"]
        controller._remote_switch_pending = (selection, False, True)
        controller._remote_selection_busy = True
        with (
            mock.patch.dict(os.environ, {"RC003_DISABLE_LIVE_INPUT": "0"}),
            mock.patch.object(controller, "_save_remote_selection", return_value=True),
            mock.patch.object(QTimer, "singleShot") as schedule,
        ):
            controller._on_remote_switch_ready((True, ""))
            schedule.assert_called_once_with(0, controller._start_bridge_process)

    def test_application_start_migrates_a_legacy_bridge_into_this_process(self):
        controller, _model = self._make_controller()
        controller._set_bridge_running(True)
        recoveries = []

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=False,
        ), mock.patch.object(
            controller,
            "_begin_bridge_restart",
            side_effect=lambda **kwargs: recoveries.append(kwargs),
        ):
            controller.startBridgeOnApplicationStart()

        self.assertEqual(recoveries, [{"automatic": True}])

    def test_full_exit_without_a_bridge_is_immediate(self):
        controller, _model = self._make_controller()
        ready = []
        controller.applicationExitReady.connect(
            lambda: ready.append(controller.applicationExitConfirmed)
        )
        with mock.patch.object(
            qt_settings_app.bridge_control_windows,
            "request_bridge_exit",
        ) as request_exit:
            controller.requestApplicationExit()

        self.assertEqual(ready, [True])
        request_exit.assert_not_called()
        self.assertFalse(controller._application_exit_requested)

    def test_full_exit_waits_for_an_in_progress_settings_save(self):
        controller, _model = self._make_controller()
        callbacks = []
        ready = []
        controller.applicationExitReady.connect(lambda: ready.append(True))
        controller._set_settings_save_busy(True)

        with mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            controller.requestApplicationExit()

            self.assertEqual(ready, [])
            self.assertTrue(controller._application_exit_requested)
            self.assertTrue(controller._application_exit_waiting_for_save)
            self.assertFalse(controller._application_exit_intent.is_set())

            controller._set_settings_save_busy(False)
            controller._begin_application_exit()
            self.assertEqual(ready, [])
            callbacks.pop()()

        self.assertEqual(ready, [True])
        self.assertFalse(controller._application_exit_requested)
        self.assertFalse(controller._application_exit_waiting_for_save)

    def test_full_exit_save_wait_is_bounded_without_spending_the_cleanup_budget(self):
        controller, _model = self._make_controller()
        callbacks = []
        failures = []
        now = [10.0]
        controller.applicationExitFailed.connect(failures.append)
        controller._set_settings_save_busy(True)

        with mock.patch.object(
            qt_settings_app.time,
            "monotonic",
            side_effect=lambda: now[0],
        ), mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            controller.requestApplicationExit()
            save_deadline = controller._application_exit_deadline
            self.assertEqual(
                save_deadline,
                now[0]
                + qt_settings_app._APPLICATION_EXIT_SAVE_WAIT_TIMEOUT_SECONDS,
            )

            now[0] += 5.0
            controller._set_settings_save_busy(False)
            controller._begin_application_exit()

            self.assertEqual(
                controller._application_exit_deadline,
                now[0] + qt_settings_app._APPLICATION_EXIT_WAIT_TIMEOUT_SECONDS,
            )
            self.assertEqual(failures, [])
            callbacks.pop()()

        self.assertFalse(controller._application_exit_requested)

    def test_full_exit_save_wait_times_out_instead_of_polling_forever(self):
        controller, _model = self._make_controller()
        callbacks = []
        failures = []
        now = [10.0]
        controller.applicationExitFailed.connect(failures.append)
        controller._set_settings_save_busy(True)

        with mock.patch.object(
            qt_settings_app.time,
            "monotonic",
            side_effect=lambda: now[0],
        ), mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            controller.requestApplicationExit()
            now[0] = controller._application_exit_deadline
            callbacks.pop()()

        self.assertEqual(
            failures,
            ["完全退出超时：设置仍在保存，请稍后重试。"],
        )
        self.assertFalse(controller._application_exit_requested)
        self.assertFalse(controller._application_exit_waiting_for_save)

    def test_full_exit_reuses_the_existing_poll_and_starts_one_bridge_stop(self):
        model = self.Model()
        background_tasks = []
        callbacks = []

        def runner(target, name):
            if name == "remote-mic-application-exit":
                background_tasks.append((target, name))
            else:
                target()

        controller = self._new_controller(
            model,
            background_task_runner=runner,
        )
        controller._set_settings_save_busy(True)

        with mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ), mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        ):
            controller.requestApplicationExit()
            self.assertEqual(len(callbacks), 1)

            controller._set_settings_save_busy(False)
            controller._begin_application_exit()
            self.assertEqual(background_tasks, [])

            callbacks.pop()()
            self.assertEqual(len(background_tasks), 1)
            self.assertEqual(
                background_tasks[0][1],
                "remote-mic-application-exit",
            )

            controller._continue_application_exit()
            self.assertEqual(len(background_tasks), 1)

    def test_full_exit_stays_open_when_an_in_progress_save_fails(self):
        saved_config = config.default_config()
        saved_config["output_endpoint_name"] = "CABLE Input"
        saved_config["output_endpoint_host_api"] = "Windows WASAPI"
        config.save_config(config.config_path(config.config_root()), saved_config)
        saved_bindings = config.default_key_bindings()
        saved_bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ESCAPE,
        ).to_dict()
        config.save_key_bindings(
            config.key_bindings_path(config.config_root()),
            saved_bindings,
        )
        endpoint = audio_output.AudioEndpoint(
            name="CABLE Input",
            host_api="Windows WASAPI",
        )
        deferred = []

        def runner(target, name):
            if name == "audio-endpoint-preflight":
                deferred.append(target)
            else:
                target()

        failures = []
        with mock.patch.object(
            audio_output,
            "enumerate_output_endpoints",
            return_value=[endpoint],
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
            side_effect=audio_output.AudioOutputUnavailableError("cannot open"),
        ):
            model = self.Model()
            controller = self._new_controller(
                model,
                background_task_runner=runner,
            )
            model.setActionTextAt(
                model.index_of("mic"),
                settings_ui._VOICE_HOLD_DISPLAY,
            )
            controller.applicationExitFailed.connect(failures.append)

            self.assertTrue(controller.saveSettings())
            self.assertTrue(controller.settingsSaveBusy)
            self.assertEqual(len(deferred), 1)

            controller.requestApplicationExit()

            self.assertTrue(controller._application_exit_requested)
            self.assertTrue(controller._application_exit_waiting_for_save)
            self.assertFalse(controller._application_exit_intent.is_set())
            deferred.pop()()

        self.assertEqual(failures, ["设置保存未完成，程序没有退出。"])
        self.assertTrue(controller.settingsDirty)
        self.assertFalse(controller._application_exit_requested)
        self.assertFalse(controller._application_exit_waiting_for_save)
        self.assertFalse(controller._application_exit_intent.is_set())

    def test_full_exit_continues_after_a_real_async_save_succeeds(self):
        saved_config = config.default_config()
        saved_config["output_endpoint_name"] = "CABLE Input"
        saved_config["output_endpoint_host_api"] = "Windows WASAPI"
        config.save_config(config.config_path(config.config_root()), saved_config)
        saved_bindings = config.default_key_bindings()
        saved_bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ESCAPE,
        ).to_dict()
        config.save_key_bindings(
            config.key_bindings_path(config.config_root()),
            saved_bindings,
        )
        endpoint = audio_output.AudioEndpoint(
            name="CABLE Input",
            host_api="Windows WASAPI",
        )
        deferred = []
        callbacks = []

        def runner(target, name):
            if name == "audio-endpoint-preflight":
                deferred.append(target)
            else:
                target()

        ready = []
        with mock.patch.object(
            audio_output,
            "enumerate_output_endpoints",
            return_value=[endpoint],
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ), mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            model = self.Model()
            controller = self._new_controller(
                model,
                background_task_runner=runner,
            )
            model.setActionTextAt(
                model.index_of("mic"),
                settings_ui._VOICE_HOLD_DISPLAY,
            )
            controller.applicationExitReady.connect(lambda: ready.append(True))

            self.assertTrue(controller.saveSettings())
            controller.requestApplicationExit()
            deferred.pop()()

            self.assertTrue(controller._application_exit_requested)
            self.assertFalse(controller._application_exit_waiting_for_save)
            self.assertTrue(controller._application_exit_intent.is_set())
            self.assertEqual(ready, [])
            callbacks.pop()()

        self.assertEqual(ready, [True])
        self.assertFalse(controller._application_exit_requested)

    def test_full_exit_waits_for_detect_and_save_driver_action(self):
        controller, _model = self._make_controller()
        ready = []
        controller.applicationExitReady.connect(lambda: ready.append(True))
        qt_settings_app._driver_action_active_event.set()

        controller.requestApplicationExit()

        self.assertEqual(ready, [])
        self.assertTrue(controller._application_exit_requested)

        qt_settings_app._driver_action_active_event.clear()
        controller._continue_application_exit()

        self.assertEqual(ready, [True])

    def test_save_settings_and_exit_waits_for_the_save_result(self):
        controller, _model = self._make_controller()
        completions = []
        finished = []
        controller.saveSettingsAndExitFinished.connect(finished.append)
        controller._save = lambda completion=None: (
            completions.append(completion) or True
        )
        controller.requestApplicationExit = mock.Mock()

        controller.saveSettingsAndExit()

        controller.requestApplicationExit.assert_not_called()
        self.assertEqual(len(completions), 1)
        completions[0](True)
        self.assertEqual(finished, [True])
        controller.requestApplicationExit.assert_called_once_with()

    def test_save_settings_and_exit_stays_open_when_save_fails(self):
        controller, _model = self._make_controller()
        completions = []
        finished = []
        controller.saveSettingsAndExitFinished.connect(finished.append)
        controller._save = lambda completion=None: (
            completions.append(completion) or True
        )
        controller.requestApplicationExit = mock.Mock()

        controller.saveSettingsAndExit()
        completions[0](False)

        self.assertEqual(finished, [False])
        controller.requestApplicationExit.assert_not_called()

    def test_save_settings_and_exit_waits_for_endpoint_preflight_before_mapping_save(self):
        saved_config = config.default_config()
        saved_config["output_endpoint_name"] = "Old Output"
        saved_config["output_endpoint_host_api"] = "Windows WASAPI"
        config.save_config(config.config_path(config.config_root()), saved_config)
        old_endpoint = audio_output.AudioEndpoint(
            name="Old Output",
            host_api="Windows WASAPI",
        )
        new_endpoint = audio_output.AudioEndpoint(
            name="New Output",
            host_api="Windows WASAPI",
        )
        deferred = []

        def runner(target, name):
            if name == "audio-endpoint-preflight":
                deferred.append(target)
            else:
                target()

        with mock.patch.object(
            audio_output,
            "enumerate_output_endpoints",
            return_value=[old_endpoint, new_endpoint],
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ):
            model = self.Model()
            controller = self._new_controller(
                model,
                background_task_runner=runner,
            )
            new_index = controller.endpointOptions.index(
                settings_ui._endpoint_display(new_endpoint)
            )
            self.assertTrue(controller.selectAndPersistOutputEndpointIndex(new_index))
            self.assertTrue(controller.endpointPreflightBusy)
            model.setActionTextAt(model.index_of("power"), "ctrl+l")

            callbacks = []
            finished = []
            controller.saveSettingsAndExitFinished.connect(finished.append)
            controller.requestApplicationExit = mock.Mock()
            with mock.patch(
                "PySide6.QtCore.QTimer.singleShot",
                side_effect=lambda _delay, callback: callbacks.append(callback),
            ):
                controller.saveSettingsAndExit()
                self.assertEqual(finished, [])
                controller.requestApplicationExit.assert_not_called()
                self.assertEqual(len(callbacks), 1)

                deferred.pop()()
                self.assertFalse(controller.endpointPreflightBusy)
                callbacks.pop()()

        self.assertEqual(finished, [True])
        controller.requestApplicationExit.assert_called_once_with()
        persisted_config = config.load_config(config.config_path(config.config_root()))
        self.assertEqual(persisted_config["output_endpoint_name"], "New Output")
        persisted_bindings = config.load_key_bindings(
            config.key_bindings_path(config.config_root())
        )
        self.assertEqual(
            key_mapping.ButtonAction.from_dict(
                persisted_bindings["bindings"]["power"]
            ).keys,
            ("ctrl", "l"),
        )

    def test_failed_async_mapping_save_and_exit_exposes_retry(self):
        controller, model = self._make_controller()
        model.setActionTextAt(model.index_of("power"), "ctrl+l")
        completions = []
        finished = []
        controller._save_mapping = lambda completion=None: (
            completions.append(completion) or True
        )
        controller.requestApplicationExit = mock.Mock()
        controller.saveSettingsAndExitFinished.connect(finished.append)

        controller.saveSettingsAndExit()
        self.assertEqual(len(completions), 1)
        completions[0](False)

        self.assertEqual(finished, [False])
        self.assertTrue(controller.mappingDirty)
        self.assertTrue(controller.mappingAutoSaveRetryAvailable)
        self.assertFalse(controller._mapping_auto_save_scheduled)
        controller.requestApplicationExit.assert_not_called()

    def test_full_exit_waits_for_the_bridge_to_stop(self):
        controller, _model = self._make_controller()
        ready = []
        controller.applicationExitReady.connect(
            lambda: ready.append(controller.applicationExitConfirmed)
        )
        with (
            mock.patch.object(
                qt_settings_app.single_instance,
                "bridge_instance_running",
                return_value=True,
            ),
            mock.patch.object(
                qt_settings_app.bridge_control_windows,
                "request_bridge_exit",
                return_value=qt_settings_app.bridge_control_windows.BridgeExitResult(
                    requested=True,
                    stopped=True,
                ),
            ),
        ):
            controller.requestApplicationExit()

        self.assertEqual(ready, [True])
        self.assertFalse(controller._application_exit_requested)

    def test_full_exit_control_failure_is_visible_and_retryable(self):
        controller, _model = self._make_controller()
        failures = []
        controller.applicationExitFailed.connect(failures.append)
        with (
            mock.patch.object(
                qt_settings_app.single_instance,
                "bridge_instance_running",
                return_value=True,
            ),
            mock.patch.object(
                qt_settings_app.bridge_control_windows,
                "request_bridge_exit",
                side_effect=RuntimeError("simulated control failure"),
            ) as request_exit,
        ):
            controller.requestApplicationExit()
            controller.requestApplicationExit()

        self.assertEqual(request_exit.call_count, 2)
        self.assertEqual(failures, ["完全退出失败：RuntimeError"] * 2)
        self.assertFalse(controller._application_exit_requested)

    def test_application_exit_ready_is_connected_to_qt_quit(self):
        callbacks = []
        quit_calls = []

        class FakeSignal:
            def connect(self, callback):
                callbacks.append(callback)

        class FakeController:
            applicationExitReady = FakeSignal()

        class FakeApplication:
            def quit(self):
                quit_calls.append(True)

        qt_settings_app._connect_application_exit(
            FakeApplication(), FakeController()
        )
        callbacks[0]()

        self.assertEqual(quit_calls, [True])

    def test_hotkey_text_uses_factory_default(self):
        controller, _ = self._make_controller()
        self.assertEqual(controller.hotkeyText, config.DEFAULT_VOICE_HOTKEY)

    def test_background_shutdown_joins_workers_and_suppresses_all_results(self):
        controller, _ = self._make_controller()
        controller._background_task_runner = None
        endpoint_started = threading.Event()
        worker_started = threading.Event()
        release_workers = threading.Event()
        worker_results = []
        original_options = list(controller.endpointOptions)

        def endpoint_payload(_config_snapshot):
            endpoint_started.set()
            release_workers.wait(2.0)
            return {
                "options": ["关闭后结果"],
                "values": [],
                "recommended_index": -1,
                "selected_index": -1,
                "migration_message": "",
            }

        def generic_worker():
            worker_started.set()
            release_workers.wait(2.0)
            worker_results.append(
                controller._emit_background_result(
                    controller._endpointOptionsRefreshReady,
                    (dict(controller._config), {"options": ["迟到结果"]}),
                )
            )

        with mock.patch.object(
            controller, "_endpoint_options_payload", side_effect=endpoint_payload
        ):
            controller._request_endpoint_options_refresh()
            controller._start_background_task(generic_worker, "shutdown-test-worker")
            self.assertTrue(endpoint_started.wait(1.0))
            self.assertTrue(worker_started.wait(1.0))

            releaser = threading.Timer(0.05, release_workers.set)
            releaser.start()
            controller.shutdownBackgroundTasks()
            releaser.join()

        self.assertEqual(len(controller._background_threads), 0)
        self.assertEqual(controller.endpointOptions, original_options)
        self.assertEqual(worker_results, [False])

        controller._on_endpoint_options_refresh_ready(
            (
                dict(controller._config),
                {
                    "options": ["迟到端点"],
                    "values": [],
                    "recommended_index": -1,
                    "selected_index": -1,
                    "migration_message": "",
                },
            )
        )
        self.assertEqual(controller.endpointOptions, original_options)
    def test_injected_background_runner_does_not_register_threads(self):
        controller, _ = self._make_controller()

        self.assertEqual(len(controller._background_threads), 0)

        controller.shutdownBackgroundTasks()
        self.assertTrue(controller._background_shutdown_event.is_set())

    def test_mapping_save_is_rejected_during_voice_hotkey_work(self):
        controller, _ = self._make_controller()
        controller._voice_hotkey_busy = True

        with mock.patch.object(config, "save_settings_pair") as save_pair:
            self.assertFalse(controller.saveSettings())

        save_pair.assert_not_called()
        self.assertIn("语音快捷键正在处理", controller.errorMessage)

    def test_mapping_save_asks_the_bridge_to_reload_immediately(self):
        # 保存映射后 bridge 必须立刻重载：话筒键警告（绑了普通动作）跟着当前
        # 生效的映射走，不能等下一次按键事件才对齐——否则改绑回语音键后切到
        # 语音页，胶囊还会弹一下旧警告。
        controller, model = self._make_controller()
        model.setActionTextAt(
            model.index_of("mic"), settings_ui._VOICE_HOLD_DISPLAY
        )
        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "reload_in_process_bridge_settings",
            return_value=True,
        ) as reload_settings:
            self.assertTrue(controller._save_mapping())
        reload_settings.assert_called_once_with()

    def test_mapping_save_is_rejected_during_audio_configuration_work(self):
        blockers = (
            (
                "bridge_launch",
                lambda controller: controller._set_bridge_launch_phase("starting"),
                lambda controller: controller._set_bridge_launch_phase("idle"),
            ),
            (
                "endpoint_preflight",
                lambda controller: setattr(controller, "_endpoint_preflight_busy", True),
                lambda controller: setattr(controller, "_endpoint_preflight_busy", False),
            ),
            (
                "driver_action",
                lambda controller: qt_settings_app._driver_action_active_event.set(),
                lambda controller: qt_settings_app._driver_action_active_event.clear(),
            ),
        )

        for name, start, stop in blockers:
            with self.subTest(name=name):
                controller, _ = self._make_controller()
                start(controller)
                try:
                    with mock.patch.object(controller, "_save") as save:
                        self.assertFalse(controller.saveSettings())
                finally:
                    stop(controller)

                save.assert_not_called()
                self.assertIn("其它操作正在进行", controller.errorMessage)

    def test_existing_right_alt_hotkey_is_preserved_when_loading_saved_config(self):
        saved = config.default_config()
        saved["voice_hotkey"] = "ralt"
        saved["voice_hotkeys"] = {"hold": "ralt"}
        config.save_config(config.config_path(config.config_root()), saved)

        controller, _ = self._make_controller()

        self.assertEqual(controller.holdVoiceHotkeyText, "ralt")

    def test_voice_mapping_ready_reads_only_the_saved_mic_mapping(self):
        controller, _ = self._make_controller()

        self.assertTrue(controller.voiceMappingReady)

        controller._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ESCAPE
        ).to_dict()
        controller.voiceMappingReadyChanged.emit()

        # A primary edit does not disable the still-mapped long-press PTT.
        self.assertTrue(controller.voiceMappingReady)
        controller._bindings["secondary_bindings"]["mic"].pop(
            key_mapping.ButtonTrigger.LONG_PRESS.value
        )
        controller.voiceMappingReadyChanged.emit()
        self.assertFalse(controller.voiceMappingReady)

        controller._bindings["bindings"]["mic"] = {"kind": "broken"}
        controller.voiceMappingReadyChanged.emit()

        self.assertFalse(controller.voiceMappingReady)

    def test_voice_keys_are_offered_only_where_their_source_allows(self):
        controller, _ = self._make_controller()
        self.assertNotIn(settings_ui._VOICE_HOLD_DISPLAY, controller.primaryActionOptions)
        self.assertNotIn(
            "开关型语音",
            controller.primaryActionOptionsFor("mic"),
        )
        # The only configured key records from the remote microphone, so the
        # remote's own voice button is the one place it may be bound.
        self.assertIn("语音1", controller.primaryActionOptionsFor("mic"))
        for button_id in ("up", "power"):
            self.assertNotIn("语音1", controller.primaryActionOptionsFor(button_id))

        # A key recording from the local microphone is an ordinary action and
        # shows up on every button.
        controller._config.update(config.add_voice_key_config(controller._config))
        controller._config.update(
            config.update_voice_key_config(
                controller._config,
                2,
                name="访谈",
                source=config.VOICE_INPUT_SOURCE_LOCAL,
            )
        )
        for button_id in ("mic", "up", "power"):
            self.assertIn("访谈", controller.primaryActionOptionsFor(button_id))
        self.assertNotIn(
            settings_ui.voice_slot_display(key_mapping.MAX_VOICE_SLOTS + 1),
            controller.primaryActionOptionsFor("mic"),
        )

    def test_secondary_options_exclude_voice_lifecycles(self):
        controller, _ = self._make_controller()
        self.assertNotIn(
            "开关型语音",
            controller.secondaryActionOptions,
        )
        self.assertNotIn(
            settings_ui._VOICE_HOLD_DISPLAY,
            controller.secondaryActionOptions,
        )
        self.assertIn(
            settings_ui.SECONDARY_UNCONFIGURED_DISPLAY,
            controller.secondaryActionOptions,
        )
        self.assertNotIn("禁用", controller.secondaryActionOptions)

    def test_element_navigation_is_available_to_every_mapping_entry(self):
        controller, _ = self._make_controller()
        self.assertIn("元素导航开关", controller.primaryActionOptions)
        self.assertIn(
            "元素导航开关",
            controller.primaryActionOptionsFor("mic"),
        )
        self.assertIn("元素导航开关", controller.secondaryActionOptions)

    def test_mouse_actions_are_available_to_every_mapping_entry(self):
        controller, _ = self._make_controller()
        mouse_actions = (
            "鼠标左键单击",
            "鼠标右键单击",
            "鼠标中键单击",
            "鼠标 X1 单击",
            "鼠标 X2 单击",
        )
        for label in mouse_actions:
            self.assertIn(label, controller.primaryActionOptions)
            self.assertIn(label, controller.primaryActionOptionsFor("mic"))
            self.assertIn(label, controller.secondaryActionOptions)
        self.assertNotIn("滚轮向上", controller.primaryActionOptions)
        self.assertNotIn("滚轮向下", controller.secondaryActionOptions)

    def test_application_display_name_comes_from_product_identity(self):
        controller, _ = self._make_controller()
        self.assertEqual(
            controller.applicationDisplayName,
            product_identity.DISPLAY_NAME,
        )

    def test_action_group_metadata_only_marks_real_group_starts(self):
        controller, _ = self._make_controller()
        self.assertEqual(controller.actionOptionGroupTitle("Escape"), "按键操作")
        self.assertTrue(controller.actionOptionStartsGroup("Escape"))
        self.assertEqual(
            controller.actionOptionGroupTitle("鼠标左键单击"),
            "鼠标操作",
        )
        self.assertFalse(controller.actionOptionStartsGroup("鼠标左键单击"))
        self.assertEqual(
            controller.actionOptionGroupTitle("元素导航开关"),
            "鼠标操作",
        )
        self.assertTrue(controller.actionOptionStartsGroup("元素导航开关"))
        self.assertEqual(controller.actionOptionGroupTitle("方向上"), "按键操作")
        self.assertFalse(controller.actionOptionStartsGroup("方向上"))
        self.assertEqual(controller.actionOptionGroupTitle("未设置"), "其他")
        self.assertFalse(controller.actionOptionStartsGroup("未设置"))
        self.assertEqual(controller.actionOptionGroupTitle("语音1"), "语音")
        self.assertEqual(controller.actionOptionGroupTitle("语音模式切换"), "语音")

    def test_editor_offers_one_generic_launch_application_option(self):
        controller, _ = self._make_controller()
        primary = controller.primaryActionOptionsFor("up")
        secondary = controller.secondaryActionOptionsFor("up")
        self.assertIn("启动应用", primary)
        self.assertIn("启动应用", secondary)
        self.assertNotIn("打开 Claude", primary)
        self.assertNotIn("打开 cmux 终端", primary)
        self.assertNotIn("打开微信", secondary)
        self.assertNotIn("滚轮向上", primary)
        self.assertIn("元素导航开关", secondary)

    def test_button_action_validation_slot_uses_the_save_model_rules(self):
        controller, _ = self._make_controller()
        self.assertEqual(
            controller.buttonActionValidationMessage(
                "back",
                "single_click",
                "not_a_key",
                "sendinput",
            ),
            "单击：不认识按键“not_a_key”，请检查键名或使用按键录入。",
        )
        self.assertEqual(
            controller.buttonActionValidationMessage(
                "back",
                "single_click",
                "ctrl+shift+p",
                "sendinput",
            ),
            "",
        )
        # Consumer controls now carry usable HID usages, so WinUHid works.
        self.assertEqual(
            controller.buttonActionValidationMessage(
                "back",
                "single_click",
                "volume_up",
                "winuhid",
            ),
            "",
        )
        # Element navigation is not an ordinary key action: it has its own host
        # path, so no injection backend applies and WinUHid must be rejected.
        self.assertIn(
            "该动作不是普通按键动作",
            controller.buttonActionValidationMessage(
                "back",
                "single_click",
                "元素导航开关",
                "winuhid",
            ),
        )

    def test_hidden_legacy_combo_never_blocks_tv_double_click_save(self):
        legacy = config.default_key_bindings()
        legacy["combo_bindings"] = {
            "modifier": "tv",
            "bindings": {
                "up": {"kind": "key_combo", "keys": ["numpad1"]}
            },
            "display_notes": {},
        }
        config.save_key_bindings(
            config.key_bindings_path(config.config_root()),
            legacy,
        )
        controller, model = self._make_controller()
        model.setSecondaryActionTextAt(
            model.index_of("tv"),
            "double_click",
            "元素导航开关",
        )

        self.assertTrue(controller.saveSettings())
        self.assertEqual(controller.errorMessage, "")

        saved = config.load_key_bindings(config.key_bindings_path(config.config_root()))
        self.assertEqual(
            saved["secondary_bindings"]["tv"]["double_click"]["kind"],
            "element_navigation_toggle",
        )
        self.assertEqual(saved["combo_bindings"]["bindings"], {})
        self.assertFalse(hasattr(controller, "comboRows"))

    def test_restore_mapping_defaults_auto_saves_and_preserves_hidden_legacy_combo(self):
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        legacy = config.default_key_bindings()
        legacy_combo = {
            "modifier": "tv",
            "bindings": {
                "up": {"kind": "key_combo", "keys": ["numpad1"]}
            },
            "display_notes": {},
        }
        legacy["combo_bindings"] = legacy_combo
        config.save_key_bindings(
            config.key_bindings_path(config.config_root()),
            legacy,
        )
        controller, _ = self._make_controller()

        controller.restoreMappingDefaults()

        self.assertTrue(controller.mappingDirty)
        self._wait_for_qt(
            app,
            lambda: not controller.mappingDirty,
            "restored mapping defaults did not auto-save",
        )
        saved = config.load_key_bindings(
            config.key_bindings_path(config.config_root())
        )
        self.assertEqual(saved["combo_bindings"], legacy_combo)

    def test_mapping_auto_save_does_not_persist_a_migrated_endpoint_draft(self):
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        saved_config = config.default_config()
        saved_config["output_endpoint_name"] = "Output (VB-Audio Point)"
        saved_config["output_endpoint_host_api"] = "Windows WDM-KS"
        config.save_config(config.config_path(config.config_root()), saved_config)
        with mock.patch.object(
            audio_output,
            "enumerate_output_endpoints",
            return_value=[
                audio_output.AudioEndpoint(
                    name="CABLE Input (VB-Audio Virtual Cable)",
                    host_api="Windows DirectSound",
                ),
                audio_output.AudioEndpoint(
                    name="CABLE Input (VB-Audio Virtual Cable)",
                    host_api="Windows WASAPI",
                ),
            ],
        ):
            controller, model = self._make_controller()
            model.setActionTextAt(model.index_of("power"), "f5")
            self.assertFalse(controller.canAutoSaveMappingBeforeExit())
            self._wait_for_qt(
                app,
                lambda: not controller.mappingDirty,
                "mapping auto-save did not finish",
            )

        persisted_config = config.load_config(config.config_path(config.config_root()))
        self.assertEqual(
            persisted_config["output_endpoint_name"],
            "Output (VB-Audio Point)",
        )
        self.assertEqual(
            persisted_config["output_endpoint_host_api"],
            "Windows WDM-KS",
        )
        self.assertTrue(controller.settingsDirty)
        self.assertIn("其它设置仍未保存", controller.statusMessage)
        saved = config.load_key_bindings(
            config.key_bindings_path(config.config_root())
        )
        power_action = key_mapping.ButtonAction.from_dict(
            saved["bindings"]["power"]
        )
        self.assertEqual(power_action.kind, key_mapping.ActionKind.KEY_COMBO)
        self.assertEqual(power_action.keys, ("f5",))

    def test_recording_a_hotkey_does_not_change_trigger_semantics(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")
        controller._on_hotkey_capture_result(
            (controller._input_operation_token, "lctrl+lwin")
        )
        self.assertEqual(captured, ["lctrl+lwin"])
        controller.hotkeyText = "lctrl+lwin"
        self.assertEqual(controller.hotkeyText, "lctrl+lwin")

    def test_qt_fallback_records_a_shortcut_when_low_level_hook_has_no_edge(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")

        control = self.Qt.KeyboardModifier.ControlModifier.value
        shift = self.Qt.KeyboardModifier.ShiftModifier.value
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_Control.value, control, "", True, False
        )
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_Shift.value, control | shift, "", True, False
        )
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_F9.value, control | shift, "", True, False
        )
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_F9.value, control | shift, "", False, False
        )

        self.assertEqual(captured, ["ctrl+shift+f9"])
        self.assertEqual(controller._qt_hotkey_tokens, [])

    def test_qt_capture_keeps_punctuation_keypad_and_backtab_identity(self):
        controller, model = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        C = self.Qt.KeyboardModifier.ControlModifier.value
        S = self.Qt.KeyboardModifier.ShiftModifier.value
        K = self.Qt.KeyboardModifier.KeypadModifier.value
        cases = [
            (self.Qt.Key.Key_BracketLeft, "\x1b", C, 0xDB, 0x1A, "left_bracket"),
            (self.Qt.Key.Key_BracketLeft, "", C, 0, 0, "left_bracket"),
            (self.Qt.Key.Key_Backtab, "\t", S, 0, 0, "tab"),
            (self.Qt.Key.Key_Plus, "+", K, 0, 0, "numpad_add"),
            (self.Qt.Key.Key_Minus, "-", K, 0, 0, "numpad_subtract"),
            (self.Qt.Key.Key_Asterisk, "*", K, 0, 0, "numpad_multiply"),
            (self.Qt.Key.Key_Slash, "/", K, 0, 0, "numpad_divide"),
            (self.Qt.Key.Key_Period, ".", K, 0, 0, "numpad_decimal"),
            (self.Qt.Key.Key_Enter, "\r", K, 0x0D, 0xE01C, "numpad_enter"),
            (self.Qt.Key.Key_Enter, "\r", 0, 0, 0, "numpad_enter"),
            (self.Qt.Key.Key_Return, "\r", K, 0, 0, "numpad_enter"),
            (self.Qt.Key.Key_Left, "", K, 0, 0, "numpad_left"),
            (self.Qt.Key.Key_Left, "", K, 0x25, 0, "numpad_left"),
            (self.Qt.Key.Key_Left, "", 0, 0x25, 0x4B, "numpad_left"),
            (self.Qt.Key.Key_Left, "", 0, 0x25, 0xE04B, "left"),
            (self.Qt.Key.Key_Left, "", 0, 0, 0, "left"),
            (self.Qt.Key.Key_Delete, "", K, 0, 0, "numpad_delete"),
            (self.Qt.Key.Key_Clear, "", K, 0, 0, "numpad_clear"),
            (self.Qt.Key.Key_Equal, "=", K, 0, 0, "unsupported_key"),
            (self.Qt.Key.Key_unknown, "", C, 0xE2, 0x56, "vk_e2"),
            (self.Qt.Key.Key_unknown, "", C, 0xE7, 0, "vk_e7"),
            (self.Qt.Key.Key_unknown, "", C, 0, 0, "unsupported_key"),
        ]
        for key, text, mods, vk, scan, expected in cases:
            with self.subTest(key=key, expected=expected):
                controller._hotkey_capture = mock.Mock()
                controller._set_input_operation_state("hotkey", "active")
                controller._reset_qt_hotkey_capture_state()
                # Native virtual keys/scan codes here describe Windows.
                with mock.patch.object(qt_settings_app.sys, "platform", "win32"):
                    for pressed in (True, False):
                        controller._capture_hotkey_qt_event(
                            key.value, mods, text, pressed, False,
                            native_virtual_key=vk, native_scan_code=scan,
                        )
                chord = captured[-1]
                self.assertEqual(chord.split("+")[-1], expected)
                result = controller.normalizeMappingHotkeyText(chord)
                self.assertEqual(result["ok"], expected in {
                    "left_bracket", "tab", "numpad_add", "numpad_subtract",
                    "numpad_multiply", "numpad_divide", "numpad_decimal", "left", "vk_e2",
                })

    def test_qt_capture_does_not_reintroduce_forwarded_chatterfly_probe(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._hotkey_capture = mock.Mock()
        controller._set_input_operation_state("hotkey", "active")
        control = self.Qt.KeyboardModifier.ControlModifier.value
        shift = self.Qt.KeyboardModifier.ShiftModifier.value
        with mock.patch.object(qt_settings_app.sys, "platform", "win32"):
            controller._capture_hotkey_qt_event(
                self.Qt.Key.Key_Control.value, control, "", True, False,
                native_virtual_key=0xA3, native_scan_code=0xE01D)
            before = list(controller._qt_hotkey_tokens)
            for pressed in (True, False):
                self.assertFalse(controller._capture_hotkey_qt_event(
                    self.Qt.Key.Key_unknown.value, control, "", pressed, False,
                    native_virtual_key=0xFC, native_scan_code=0))
            self.assertEqual(controller._qt_hotkey_tokens, before)
            self.assertEqual(captured, [])
            controller._capture_hotkey_qt_event(
                self.Qt.Key.Key_Shift.value, control | shift, "", True, False,
                native_virtual_key=0xA1, native_scan_code=0x36)
            for pressed in (True, False):
                controller._capture_hotkey_qt_event(
                    self.Qt.Key.Key_0.value, control | shift, "", pressed, False,
                    native_virtual_key=0x30, native_scan_code=0x0B)
        self.assertEqual(captured, ["rctrl+rshift+0"])

    def test_readable_mapping_labels_never_replace_the_stored_key_tokens(self):
        controller, model = self._make_controller()
        row = model.index_of("up")
        model.setActionTextAt(row, "左 Ctrl + [")
        model.setSecondaryActionTextAt(row, "double_click", "Ctrl + 小键盘加号")
        self.assertEqual(model.to_display_map()["up"], "lctrl+left_bracket")
        self.assertEqual(model.data(model.index(row, 0), model.ActionTextRole), "左 Ctrl + [")
        self.assertEqual(model.to_secondary_display_map()["up"]["double_click"], "ctrl+numpad_add")
        self.assertEqual(controller.formatHotkeyText("lctrl+left_bracket"), "左 Ctrl + [")
        self.assertEqual(controller._qt_hotkey_pressed_keys, set())

    def test_qt_fallback_keeps_modifier_only_shortcuts_representable(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")

        control = self.Qt.KeyboardModifier.ControlModifier.value
        shift = self.Qt.KeyboardModifier.ShiftModifier.value
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_Control.value, control, "", True, False
        )
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_Shift.value, control | shift, "", True, False
        )
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_Shift.value, control, "", False, False
        )
        controller.captureHotkeyQtEvent(
            self.Qt.Key.Key_Control.value, 0, "", False, False
        )

        self.assertEqual(captured, ["ctrl+shift"])

    def _record_qt_native_edge(
        self, controller, key, pressed, vk=0, scan=0, modifiers=0, auto_repeat=False
    ):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        event = QKeyEvent(
            QEvent.Type.KeyPress if pressed else QEvent.Type.KeyRelease,
            key.value,
            self.Qt.KeyboardModifier(modifiers),
            scan,
            vk,
            0,
            "",
            auto_repeat,
        )
        with mock.patch.object(qt_settings_app.sys, "platform", "win32"):
            return controller.eventFilter(None, event)

    def test_navigation_leaves_qt_keyboard_alone_but_accepts_remote_mapping(self):
        from PySide6.QtWidgets import QApplication
        from motedeck import element_navigation_runtime
        app = QApplication.instance() or QApplication([])
        host = element_navigation_runtime._load_prototype()._load_element_navigation_windows_host()
        control = qt_settings_app.element_navigation_control_windows
        controller, _ = self._make_controller()
        self.addCleanup(app.removeEventFilter, controller)
        actions = []
        client = control.EmbeddedElementNavigationClient()
        client.bind(host.EmbeddedElementNavigationRuntime(
            mock.Mock(), mock.Mock(), mock.Mock(), mapped_input=lambda vk: actions.append(vk) or True,
        ))
        with mock.patch.object(control, "_DEFAULT_CLIENT", client):
            self.assertFalse(self._record_qt_native_edge(controller, self.Qt.Key.Key_Up, True))
            self.assertFalse(self._record_qt_native_edge(controller, self.Qt.Key.Key_Up, False))
            self.assertTrue(control.route_mapped_navigation_key(host.VK_UP))
            self.assertEqual(actions, [host.VK_UP])
            self.assertFalse(self._record_qt_native_edge(controller, self.Qt.Key.Key_A, True))

    def test_navigation_qt_fallback_preserves_shortcut_capture_priority(self):
        controller, _ = self._make_controller()
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")
        with mock.patch.object(qt_settings_app.element_navigation_control_windows,
                               "route_local_navigation_key", return_value=True) as route:
            self._record_qt_native_edge(controller, self.Qt.Key.Key_Up, True)
            self._record_qt_native_edge(controller, self.Qt.Key.Key_Up, False)
            route.assert_not_called()

    def test_qt_fallback_preserves_native_modifier_sides(self):
        cases = (
            ("ralt", self.Qt.Key.Key_Alt, 0xA5, 0, "AltModifier"),
            ("ralt", self.Qt.Key.Key_Alt, 0x12, 0xE038, "AltModifier"),
            ("ralt", self.Qt.Key.Key_AltGr, 0x12, 0xE038, "GroupSwitchModifier"),
            ("lalt", self.Qt.Key.Key_Alt, 0x12, 0x38, "AltModifier"),
            ("rctrl", self.Qt.Key.Key_Control, 0x11, 0xE01D, "ControlModifier"),
            ("lctrl", self.Qt.Key.Key_Control, 0x11, 0x1D, "ControlModifier"),
            ("rshift", self.Qt.Key.Key_Shift, 0x10, 0x36, "ShiftModifier"),
            ("lshift", self.Qt.Key.Key_Shift, 0x10, 0x2A, "ShiftModifier"),
            ("rwin", self.Qt.Key.Key_Meta, 0x5C, 0xE05C, "MetaModifier"),
            ("lwin", self.Qt.Key.Key_Meta, 0x5B, 0xE05B, "MetaModifier"),
        )
        for token, key, vk, scan, flag_name in cases:
            with self.subTest(token=token, vk=vk, scan=scan):
                controller, _ = self._make_controller()
                captured = []
                controller.hotkeyCaptured.connect(captured.append)
                controller._hotkey_capture = object()
                controller._set_input_operation_state("hotkey", "active")
                flags = getattr(self.Qt.KeyboardModifier, flag_name).value
                self.assertTrue(self._record_qt_native_edge(
                    controller, key, True, vk, scan, flags
                ))
                self.assertEqual(captured, [])
                self.assertTrue(self._record_qt_native_edge(
                    controller, key, False, vk, scan
                ))
                self.assertEqual(captured, [token])
                self.assertEqual(hotkey.HotkeySpec.parse(captured[0]).key, token)

    def test_qt_fallback_right_alt_space_does_not_add_generic_alt(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")
        alt = self.Qt.KeyboardModifier.AltModifier.value
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, True, 0x12, 0xE038)
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Space, True, 0x20, 0x39, alt)
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Space, False, 0x20, 0x39, alt)
        self.assertEqual(captured, ["ralt+space"])

    def test_qt_fallback_waits_for_both_alt_sides_to_be_released(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")
        alt = self.Qt.KeyboardModifier.AltModifier.value
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, True, 0x12, 0x38)
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, True, 0x12, 0xE038, alt)
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, False, 0x12, 0xE038, alt)
        self.assertEqual(captured, [])
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, False, 0x12, 0x38)
        self.assertEqual(captured, ["lalt+ralt"])

    def test_qt_fallback_replaces_flag_only_alt_with_its_native_edge(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")
        alt = self.Qt.KeyboardModifier.AltModifier.value
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Shift, True, 0x10, 0x2A, alt)
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, True, 0x12, 0xE038)
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Shift, False, 0x10, 0x2A, alt)
        self.assertEqual(captured, [])
        self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, False, 0x12, 0xE038)
        self.assertEqual(captured, ["ralt+lshift"])

    def test_qt_fallback_does_not_guess_alt_side_without_native_identity(self):
        for vk, scan in ((0, 0), (0x12, 0)):
            with self.subTest(vk=vk, scan=scan):
                controller, _ = self._make_controller()
                captured = []
                controller.hotkeyCaptured.connect(captured.append)
                controller._hotkey_capture = object()
                controller._set_input_operation_state("hotkey", "active")
                self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, True, vk, scan)
                self._record_qt_native_edge(controller, self.Qt.Key.Key_Alt, False, vk, scan)
                self.assertEqual(captured, ["alt"])
                with self.assertRaises(hotkey.HotkeyParseError):
                    hotkey.HotkeySpec.parse(captured[0])

    def test_qt_fallback_ignores_auto_repeat_and_events_outside_recording(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        key = self.Qt.Key.Key_Alt
        self.assertFalse(self._record_qt_native_edge(controller, key, True, 0x12, 0xE038))
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")
        self._record_qt_native_edge(controller, key, True, 0x12, 0xE038)
        self._record_qt_native_edge(controller, key, False, 0x12, 0xE038, auto_repeat=True)
        self.assertEqual(captured, [])
        self._record_qt_native_edge(controller, key, True, 0x12, 0xE038, auto_repeat=True)
        self._record_qt_native_edge(controller, key, False, 0x12, 0xE038)
        self.assertEqual(captured, ["ralt"])
        self.assertEqual(controller._qt_hotkey_tokens, [])
        self.assertEqual(controller._qt_hotkey_pressed_keys, set())

    def test_late_hotkey_results_are_ignored_after_cleanup_or_exit_begins(self):
        cases = (
            "stopping",
            "cleanup",
            "hide",
            "exit_requested",
            "exit_confirmed",
            "exit_intent",
        )
        for case in cases:
            with self.subTest(case=case):
                controller, _ = self._make_controller()
                captured = []
                controller.hotkeyCaptured.connect(captured.append)
                controller._hotkey_capture = object()
                controller._set_input_operation_state("hotkey", "active")
                if case == "stopping":
                    controller._set_input_operation_state("hotkey", "stopping")
                elif case == "cleanup":
                    controller._input_cleanup_requested = True
                elif case == "hide":
                    controller._window_hide_requested = True
                elif case == "exit_requested":
                    controller._application_exit_requested = True
                elif case == "exit_confirmed":
                    controller._application_exit_confirmed = True
                else:
                    controller._application_exit_intent.set()

                controller._on_hotkey_capture_result(
                    (controller._input_operation_token, "ctrl+alt+n")
                )

                self.assertEqual(captured, [])

    def test_hotkey_captured_during_start_is_delivered_after_hook_start_finishes(self):
        controller, _ = self._make_controller()
        captured = []
        instances = []

        class ImmediateCapture:
            def __init__(self, callback, *, accept_injected=False, isolated=False, on_error=None):
                self._callback = callback
                self.accept_injected = accept_injected
                self.is_running = False
                instances.append(self)

            def start(self):
                self._callback("lctrl+lshift+f8")

            def stop(self):
                self.is_running = False

        def on_captured(chord):
            captured.append(chord)
            controller.stopHotkeyCapture()

        controller.hotkeyCaptured.connect(on_captured)
        with mock.patch.object(
            qt_settings_app.hotkey_capture_windows,
            "HotkeyCapture",
            ImmediateCapture,
        ):
            controller.startHotkeyCapture()

        self.assertEqual(captured, ["lctrl+lshift+f8"])
        self.assertTrue(instances[0].accept_injected)
        self.assertFalse(controller.hotkeyCaptureReady)
        self.assertFalse(controller.hotkeyCaptureActive)
        self.assertIsNone(controller._hotkey_capture)
        self.assertIsNone(controller._pending_hotkey_capture_result)

    def test_hotkey_cancel_or_child_failure_wins_over_late_start_and_result(self):
        for failed in (False, True):
            with self.subTest(child_failed=failed):
                controller, _ = self._make_controller()
                captured, errors = [], []
                controller.hotkeyCaptured.connect(captured.append)
                controller.hotkeyCaptureError.connect(errors.append)
                controller._set_input_operation_state("hotkey", "starting")
                controller._input_operation_cancel_event = threading.Event()
                token = controller._input_operation_token
                capture = mock.Mock()
                if failed:
                    controller._on_hotkey_capture_failed((token, "录入已中断"))
                else:
                    controller.stopHotkeyCapture()
                controller._on_hotkey_capture_result((token, "rctrl+rshift+0"))
                controller._on_input_operation_ready((
                    token, "start", qt_settings_app._InputStartResult(
                        "hotkey", True, hotkey_capture=capture,
                    ),
                ))
                self.assertEqual(captured, [])
                self.assertEqual(errors, ["录入已中断"] if failed else [])
                self.assertEqual(controller._input_operation_phase, "idle")
                self.assertIsNone(controller._pending_hotkey_capture_result)
                capture.stop.assert_called_once_with()

    def test_stale_hotkey_child_failure_cannot_stop_a_new_recording(self):
        controller, _ = self._make_controller()
        controller._set_input_operation_state("hotkey", "active")
        with mock.patch.object(controller, "_request_input_stop") as stop:
            controller._on_hotkey_capture_failed((controller._input_operation_token - 1, "旧错误"))
        stop.assert_not_called()

    def test_hotkey_capture_ready_only_after_the_hook_is_active(self):
        controller, _ = self._make_controller()

        controller._set_input_operation_state("hotkey", "starting")
        self.assertTrue(controller.hotkeyCaptureActive)
        self.assertFalse(controller.hotkeyCaptureReady)

        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")
        self.assertTrue(controller.hotkeyCaptureReady)

        controller._set_input_operation_state("hotkey", "stopping")
        self.assertFalse(controller.hotkeyCaptureReady)

    def test_hotkey_result_from_an_older_operation_is_ignored(self):
        controller, _ = self._make_controller()
        captured = []
        controller.hotkeyCaptured.connect(captured.append)
        controller._input_operation_token = 4
        controller._hotkey_capture = object()
        controller._set_input_operation_state("hotkey", "active")

        controller._on_hotkey_capture_result((3, "ctrl+alt+n"))

        self.assertEqual(captured, [])

    def test_launch_status_starts_as_the_not_started_constant(self):
        controller, _ = self._make_controller()
        self.assertEqual(controller.launchStatusText, settings_ui.LAUNCH_NOT_STARTED_TEXT)
        self.assertFalse(controller.bridgeRunning)

    def test_other_windows_session_status_is_not_shown_or_restarted(self):
        other_identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__,
            frozen=False,
            source_root=Path(self._tmpdir.name) / "other-session",
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=2222,
            identity=other_identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_active=True,
            session_id=2,
        )
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()

        with mock.patch.object(
            bridge_runtime_status.sys,
            "platform",
            "win32",
        ), mock.patch.object(
            bridge_runtime_status,
            "_default_status_scope",
            bridge_runtime_status._STATUS_SCOPE_UNSET,
        ), mock.patch.object(
            qt_settings_app.single_instance,
            "current_process_session_id",
            return_value=1,
        ):
            controller, _ = self._make_controller()

        self.assertTrue(controller.bridgeRunning)
        self.assertFalse(controller.bridgeConnected)
        self.assertFalse(controller.bridgeRestartRecommended)
        self.assertEqual(controller.rawInputState, "unknown")
        self.assertEqual(controller.hidTapState, "unknown")

    def test_launch_status_recognizes_an_existing_bridge(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()

        controller, _ = self._make_controller()

        self.assertTrue(controller.bridgeRunning)
        self.assertFalse(controller.bridgeConnected)
        self.assertEqual(controller.bridgeLaunchPhase, "waiting")
        self.assertIn("服务运行中", controller.launchStatusText)
        self.assertIn("状态未知", controller.launchStatusText)

    def test_launch_status_reads_the_bridge_reported_connected_state(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
        )

        controller, _ = self._make_controller()

        self.assertTrue(controller.bridgeRunning)
        self.assertTrue(controller.bridgeConnected)
        self.assertEqual(controller.bridgeLaunchPhase, "connected")
        self.assertIn("小米蓝牙遥控器 2 Pro 已连接", controller.launchStatusText)

    def test_bluetooth_connection_hint_distinguishes_pairing_and_live_connection(self):
        from motedeck.bluetooth_connection_diagnostics import BluetoothConnectionObservation
        controller, _ = self._make_controller()
        changes = []
        controller.bridgeConnectionStateChanged.connect(lambda: changes.append(True))
        states = bridge_runtime_status.BridgeConnectionState
        for state, observation, expected in (
            (states.RETRY_WAIT, BluetoothConnectionObservation(True, False, "unreachable", "voice_service"), "当前未连接本机"),
            (states.RETRY_WAIT, BluetoothConnectionObservation(True, True, "access_denied", "characteristics"), "Windows 拒绝"),
            (states.CONNECTED, BluetoothConnectionObservation(True, True, "success", "ready"), "蓝牙通信正常"),
        ):
            status = bridge_runtime_status.publish_status(config.config_root(), state, bluetooth_connection=observation)
            controller._set_bridge_input_states(status)
            self.assertIn(expected, controller.bluetoothConnectionText)
        self.assertEqual(len(changes), 3)
        controller._set_bridge_input_states(None)
        self.assertEqual(controller.bluetoothConnectionText, "")

    def test_retry_wait_status_is_exposed_as_a_connection_failure(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.RETRY_WAIT,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ):
            controller, _ = self._make_controller()

        self.assertTrue(controller.bridgeRunning)
        self.assertFalse(controller.bridgeConnected)
        self.assertEqual(controller.bridgeConnectionState, "retry_wait")
        self.assertTrue(controller.bridgeReconnectAvailable)
        self.assertIn("连接失败，等待重试", controller.launchStatusText)

    def test_waiting_current_bridge_exposes_immediate_reconnect(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ):
            controller, _ = self._make_controller()

        self.assertTrue(controller.bridgeRunning)
        self.assertFalse(controller.bridgeConnected)
        self.assertTrue(controller.bridgeReconnectAvailable)
        self.assertFalse(controller.bridgeReconnectBusy)

    def test_connecting_current_bridge_does_not_expose_immediate_reconnect(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTING,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ):
            controller, _ = self._make_controller()

        self.assertTrue(controller.bridgeRunning)
        self.assertFalse(controller.bridgeConnected)
        self.assertEqual(controller.bridgeConnectionState, "connecting")
        self.assertFalse(controller.bridgeReconnectAvailable)

    def test_immediate_reconnect_wakes_worker_and_throttles_repeated_clicks(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        callbacks = []
        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ), mock.patch.object(
            qt_settings_app.bridge_launcher,
            "reconnect_in_process_bridge_now",
            return_value=True,
        ) as reconnect, mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda delay, callback: callbacks.append((delay, callback)),
        ):
            controller, _ = self._make_controller()
            controller.reconnectBridgeNow()
            controller.reconnectBridgeNow()

        reconnect.assert_called_once_with()
        self.assertTrue(controller.bridgeReconnectBusy)
        self.assertEqual(controller.bridgeLaunchPhase, "reconnecting")
        self.assertIn("正在立即连接", controller.launchStatusText)
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(
            callbacks[0][0],
            qt_settings_app._BRIDGE_RECONNECT_BUSY_TIMEOUT_MS,
        )

        with mock.patch.object(controller, "_refresh_bridge_status") as refresh:
            callbacks[0][1]()

        self.assertFalse(controller.bridgeReconnectBusy)
        refresh.assert_called_once_with()

    def test_reconnect_feedback_yields_to_a_restart_recommendation(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        path = bridge_runtime_status.status_path(config.config_root())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '{"schema":1,"state":"waiting_for_device","pid":4321,'
            '"updated_at":1}',
            encoding="utf-8",
        )

        controller, _ = self._make_controller()
        controller._set_bridge_reconnect_busy(True)
        controller.refreshBridgeState()

        self.assertTrue(controller.bridgeRestartRecommended)
        self.assertFalse(controller.bridgeReconnectAvailable)
        self.assertFalse(controller.bridgeReconnectBusy)
        self.assertNotEqual(controller.bridgeLaunchPhase, "reconnecting")

    def test_bridge_status_error_clears_immediate_reconnect_state(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ):
            controller, _ = self._make_controller()
        controller._set_bridge_reconnect_busy(True)

        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            side_effect=single_instance.SingleInstanceUnavailableError(
                "status unavailable"
            ),
        ):
            controller.refreshBridgeState()

        self.assertFalse(controller.bridgeRunning)
        self.assertFalse(controller.bridgeReconnectAvailable)
        self.assertFalse(controller.bridgeReconnectBusy)
        self.assertEqual(controller.bridgeLaunchPhase, "unknown")

    def test_immediate_reconnect_accepts_an_already_recovered_connection(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ):
            controller, _ = self._make_controller()
            bridge_runtime_status.publish_status(
                config.config_root(),
                bridge_runtime_status.BridgeConnectionState.CONNECTED,
                pid=4321,
                identity=identity,
                raw_input_state="ready",
                hid_tap_state=frida_compat.HidTapState.READY.value,
            )
            with mock.patch.object(
                qt_settings_app.bridge_launcher,
                "reconnect_in_process_bridge_now",
            ) as reconnect:
                controller.reconnectBridgeNow()

        reconnect.assert_not_called()
        self.assertTrue(controller.bridgeConnected)
        self.assertFalse(controller.bridgeReconnectAvailable)
        self.assertEqual(controller.errorMessage, "")

    def test_immediate_reconnect_reports_when_the_service_already_stopped(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ):
            controller, _ = self._make_controller()
        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=False,
        ):
            controller.reconnectBridgeNow()

        self.assertFalse(controller.bridgeRunning)
        self.assertFalse(controller.bridgeReconnectAvailable)
        self.assertIn("打开服务开关", controller.errorMessage)
        self.assertNotIn("重新启动", controller.errorMessage)

    def test_immediate_reconnect_delivery_failure_asks_to_retry_later(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ), mock.patch.object(
            qt_settings_app.bridge_launcher,
            "reconnect_in_process_bridge_now",
            return_value=False,
        ):
            controller, _ = self._make_controller()
            controller.reconnectBridgeNow()

        self.assertFalse(controller.bridgeReconnectAvailable)
        self.assertIn("稍后再试", controller.errorMessage)
        self.assertNotIn("重新启动", controller.errorMessage)

    def test_current_bridge_status_exposes_version_channels_and_recent_button(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_key_physicalizer_state="ready",
            last_button_at=time.time(),
            last_button_source="hid",
        )

        controller, _ = self._make_controller()

        self.assertIn("当前版本", controller.launchStatusText)
        self.assertIn("两个按键通道正常", controller.launchStatusText)
        self.assertIn("刚收到按键", controller.launchStatusText)
        self.assertEqual(controller.rawInputState, "ready")
        self.assertEqual(controller.hidTapState, frida_compat.HidTapState.READY.value)
        self.assertFalse(controller.bridgeRestartRecommended)

    def test_bridge_refresh_updates_input_states_after_the_remote_wakes(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            identity=identity,
            raw_input_state="no_device",
            hid_tap_state=frida_compat.HidTapState.WAITING_HOST.value,
        )

        with mock.patch.object(
            qt_settings_app.bridge_launcher,
            "in_process_bridge_running",
            return_value=True,
        ):
            controller, _ = self._make_controller()

        self.assertEqual(controller.rawInputState, "no_device")
        self.assertEqual(
            controller.hidTapState,
            frida_compat.HidTapState.WAITING_HOST.value,
        )
        changes = []
        controller.bridgeInputStateChanged.connect(
            lambda: changes.append(
                (controller.rawInputState, controller.hidTapState)
            )
        )

        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )
        controller.refreshBridgeState()

        self.assertTrue(controller.bridgeConnected)
        self.assertEqual(controller.rawInputState, "ready")
        self.assertEqual(controller.hidTapState, frida_compat.HidTapState.READY.value)
        self.assertEqual(
            changes,
            [("ready", frida_compat.HidTapState.READY.value)],
        )

    def test_bridge_stop_clears_live_input_states(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )
        controller, _ = self._make_controller()

        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=False,
        ):
            controller.refreshBridgeState()

        self.assertFalse(controller.bridgeRunning)
        self.assertEqual(controller.rawInputState, "unknown")
        self.assertEqual(controller.hidTapState, "unknown")

    def test_unknown_voice_shortcut_channel_is_not_reported_as_all_normal(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_key_physicalizer_state="unknown",
        )

        controller, _ = self._make_controller()

        self.assertNotIn("两个按键通道正常", controller.launchStatusText)
        self.assertIn("语音快捷键通道正在检查", controller.launchStatusText)

    def test_recovering_voice_shortcut_channel_is_not_reported_as_all_normal(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_key_physicalizer_state="recovering",
        )

        controller, _ = self._make_controller()

        self.assertNotIn("两个按键通道正常", controller.launchStatusText)
        self.assertIn(
            "自定义按键映射可用；语音快捷键通道正在恢复",
            controller.launchStatusText,
        )

    def test_failed_voice_shortcut_channel_is_reported_directly(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_key_physicalizer_state="failed",
        )

        controller, _ = self._make_controller()

        self.assertNotIn("两个按键通道正常", controller.launchStatusText)
        self.assertIn(
            "自定义按键映射可用；语音快捷键通道异常",
            controller.launchStatusText,
        )
        self.assertEqual(controller.voiceKeyPhysicalizerState, "failed")
        self.assertTrue(controller.bridgeRestartRecommended)

        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_key_physicalizer_state="ready",
        )
        controller.refreshBridgeState()

        self.assertEqual(controller.voiceKeyPhysicalizerState, "ready")
        self.assertFalse(controller.bridgeRestartRecommended)

    def test_missing_bridge_status_requires_restart_after_the_bounded_wait(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        started_at = 120.0
        with mock.patch.object(
            qt_settings_app.time,
            "monotonic",
            return_value=started_at,
        ):
            controller, _ = self._make_controller()

        self.assertFalse(controller.bridgeRestartRecommended)
        self.assertEqual(controller.bridgeLaunchPhase, "waiting")

        with mock.patch.object(
            qt_settings_app.time,
            "monotonic",
            return_value=(
                started_at + qt_settings_app._BRIDGE_STATUS_MISSING_AFTER_SECONDS
            ),
        ):
            controller.refreshBridgeState()

        self.assertTrue(controller.bridgeRestartRecommended)
        self.assertEqual(controller.bridgeLaunchPhase, "failed")
        self.assertIn("服务状态异常", controller.launchStatusText)

        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_key_physicalizer_state="ready",
        )
        controller.refreshBridgeState()

        self.assertTrue(controller.bridgeConnected)
        self.assertFalse(controller.bridgeRestartRecommended)
        self.assertEqual(controller.bridgeLaunchPhase, "connected")
        self.assertIsNone(controller._bridge_status_missing_since)

    def test_raw_input_ready_with_failed_tap_reports_all_custom_mapping_disabled(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.FAILED.value,
        )

        controller, _ = self._make_controller()

        self.assertIn(
            "Windows 原始按键可用；自定义按键映射已停用",
            controller.launchStatusText,
        )

    def test_voice_runtime_failure_refreshes_settings_properties(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=bridge_runtime_status.current_runtime_identity(
                qt_settings_app.__version__
            ),
            voice_runtime_state=(
                bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED
            ),
            voice_runtime_provider="wetype",
            voice_runtime_updated_at=42.0,
        )

        controller, _ = self._make_controller()

        self.assertEqual(
            controller.voiceRuntimeState,
            bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED,
        )

    def test_unknown_wetype_capture_is_shown_without_start_failure(self):
        from motedeck import remote_selection
        controller, _ = self._make_controller()
        status = bridge_runtime_status.BridgeRuntimeStatus(
            schema=bridge_runtime_status.SCHEMA_VERSION,
            state=bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321, updated_at=time.time(),
            voice_runtime_state=bridge_runtime_status.VOICE_RUNTIME_HOST_UNCONFIRMED,
            voice_runtime_provider="wetype", voice_active=False)
        for profile in (remote_selection.RC003_PROFILE,):
            with self.subTest(profile=profile), mock.patch.object(remote_selection, "active_profile", return_value=profile):
                text = controller._describe_runtime_status(status)
                self.assertIn("已收到声音，未确认微信开麦", text)
                self.assertIn("若未输入文字，请松开后重试", text)
                self.assertNotIn("启动失败", text)

    def test_legacy_bridge_recommends_manual_restart_without_auto_stopping(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        path = bridge_runtime_status.status_path(config.config_root())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '{"schema":1,"state":"connected","pid":4321,"updated_at":1}',
            encoding="utf-8",
        )

        controller, _ = self._make_controller()
        callbacks = []
        with mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            controller.refreshBridgeState()

        self.assertTrue(controller.bridgeRestartRecommended)
        self.assertEqual(callbacks, [])

    def test_mismatched_idle_bridge_schedules_only_one_controlled_recovery(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__,
            frozen=False,
            source_root=Path(self._tmpdir.name) / "other-build",
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
        )
        controller, _ = self._make_controller()
        callbacks = []
        recoveries = []

        with mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            controller.refreshBridgeState()
            controller.refreshBridgeState()
            self.assertEqual(len(callbacks), 1)
            with mock.patch.object(
                controller,
                "_begin_bridge_restart",
                side_effect=lambda **kwargs: recoveries.append(kwargs),
            ):
                callbacks.pop()()

        self.assertEqual(recoveries, [{"automatic": True}])

    def test_manual_restart_refuses_to_interrupt_active_voice(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        identity = bridge_runtime_status.current_runtime_identity(
            qt_settings_app.__version__
        )
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=identity,
            voice_active=True,
        )
        controller, _ = self._make_controller()

        with mock.patch.object(
            qt_settings_app.bridge_control_windows,
            "request_bridge_exit",
        ) as request_exit:
            controller.restartBridge()

        request_exit.assert_not_called()
        self.assertIn("正在语音输入", controller.errorMessage)

    def test_legacy_handoff_still_stops_when_stale_status_reports_active_voice(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        bridge_runtime_status.publish_status(
            config.config_root(),
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            identity=bridge_runtime_status.current_runtime_identity(
                qt_settings_app.__version__
            ),
            voice_active=True,
        )
        controller, _ = self._make_controller()

        with mock.patch.object(
            qt_settings_app.bridge_control_windows,
            "request_bridge_exit",
            return_value=qt_settings_app.bridge_control_windows.BridgeExitResult(
                True,
                False,
                "test stop failed",
            ),
        ) as request_exit:
            controller._begin_bridge_restart(
                automatic=True,
                allow_active_voice=True,
            )

        request_exit.assert_called_once_with(reason="automatic_restart")
        self.assertEqual(controller.bridgeLaunchPhase, "failed")
        self.assertIn("test stop failed", controller.launchStatusText)

    def test_live_bridge_refresh_tracks_external_start_and_exit(self):
        controller, _ = self._make_controller()

        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        ):
            controller.refreshBridgeState()

        self.assertTrue(controller.bridgeRunning)
        self.assertEqual(controller.bridgeLaunchPhase, "waiting")
        self.assertIn("状态未知", controller.launchStatusText)

        controller.refreshBridgeState()

        self.assertFalse(controller.bridgeRunning)
        self.assertEqual(
            controller.launchStatusText,
            settings_ui.LAUNCH_NOT_STARTED_TEXT,
        )

    def test_bridge_refresh_does_not_mistake_active_loopback_guard_for_bridge(self):
        controller, _ = self._make_controller()
        qt_settings_app._vb_cable_test_active_event.set()
        try:
            with mock.patch.object(
                qt_settings_app.single_instance,
                "bridge_instance_running",
            ) as status_probe:
                running = controller._refresh_bridge_status()
        finally:
            qt_settings_app._vb_cable_test_active_event.clear()

        self.assertFalse(running)
        self.assertFalse(controller.bridgeRunning)
        status_probe.assert_not_called()

    def test_live_bridge_refresh_recovers_after_an_unknown_initial_state(self):
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            side_effect=single_instance.SingleInstanceUnavailableError(
                "status unavailable"
            ),
        )
        self._bridge_status_patch.start()
        controller, _ = self._make_controller()
        self.assertEqual(
            controller.launchStatusText,
            settings_ui.LAUNCH_STATUS_UNKNOWN_TEXT,
        )

        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=False,
        ):
            controller.refreshBridgeState()

        self.assertFalse(controller.bridgeRunning)
        self.assertEqual(
            controller.launchStatusText,
            settings_ui.LAUNCH_NOT_STARTED_TEXT,
        )

    def test_unsupported_saved_wdmks_endpoint_preselects_preferred_cable_input(self):
        saved = config.default_config()
        saved["output_endpoint_name"] = "Output (VB-Audio Point)"
        saved["output_endpoint_host_api"] = "Windows WDM-KS"
        config.save_config(config.config_path(config.config_root()), saved)
        endpoints = [
            audio_output.AudioEndpoint(
                name="CABLE Input (VB-Audio Virtual Cable)",
                host_api="Windows DirectSound",
            ),
            audio_output.AudioEndpoint(
                name="CABLE Input (VB-Audio Virtual Cable)",
                host_api="Windows WASAPI",
            ),
        ]

        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ):
            controller, _ = self._make_controller()

        selected = controller.endpointOptions[controller.selectedEndpointIndex]
        self.assertIn("CABLE Input", selected)
        self.assertIn("Windows WASAPI", selected)
        self.assertIn("WDM-KS", controller.statusMessage)
        self.assertIn("重新选择该端点以自动保存", controller.statusMessage)
        self.assertTrue(controller.settingsDirty)

    def test_endpoint_recommendation_prefers_unique_cable_input_wasapi(self):
        endpoints = [
            audio_output.AudioEndpoint(
                name="CABLE Input (VB-Audio Virtual Cable)",
                host_api="Windows DirectSound",
            ),
            audio_output.AudioEndpoint(
                name="Speakers",
                host_api="Windows WASAPI",
            ),
            audio_output.AudioEndpoint(
                name="CABLE Input (VB-Audio Virtual Cable)",
                host_api="Windows WASAPI",
            ),
        ]

        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ):
            controller, _ = self._make_controller()

        self.assertEqual(
            controller.endpointOptions[controller.recommendedEndpointIndex],
            settings_ui._endpoint_display(endpoints[2]),
        )
        self.assertTrue(
            all("推荐" not in option for option in controller.endpointOptions),
            "the display-only recommendation must never pollute saved endpoint text",
        )

    def test_endpoint_recommendation_prefers_the_16ch_cable_endpoint(self):
        endpoints = [
            audio_output.AudioEndpoint(
                name="CABLE Input (VB-Audio Virtual Cable)",
                host_api="Windows WASAPI",
            ),
            audio_output.AudioEndpoint(
                name="CABLE In 16ch (VB-Audio Virtual Cable)",
                host_api="Windows DirectSound",
            ),
            audio_output.AudioEndpoint(
                name="CABLE In 16ch (VB-Audio Virtual Cable)",
                host_api="Windows WASAPI",
            ),
        ]

        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ):
            controller, _ = self._make_controller()

        self.assertGreaterEqual(controller.recommendedEndpointIndex, 0)
        self.assertEqual(
            controller.endpointOptions[controller.recommendedEndpointIndex],
            settings_ui._endpoint_display(endpoints[2]),
            "the 16-channel cable is less likely to be held by meeting apps",
        )

    def test_endpoint_recommendation_falls_back_to_unique_directsound_cable_input(self):
        endpoints = [
            audio_output.AudioEndpoint(
                name="Speakers",
                host_api="Windows WASAPI",
            ),
            audio_output.AudioEndpoint(
                name="CABLE Input",
                host_api="Windows DirectSound",
            ),
        ]

        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ):
            controller, _ = self._make_controller()

        self.assertGreaterEqual(controller.recommendedEndpointIndex, 0)
        self.assertEqual(
            controller.endpointOptions[controller.recommendedEndpointIndex],
            settings_ui._endpoint_display(endpoints[1]),
        )

    def test_endpoint_recommendation_fails_closed_for_unsupported_or_ambiguous_matches(self):
        cases = (
            [
                audio_output.AudioEndpoint(
                    name="CABLE Input",
                    host_api="MME",
                )
            ],
            [
                audio_output.AudioEndpoint(
                    name="CABLE Input",
                    host_api="Windows WASAPI",
                ),
                audio_output.AudioEndpoint(
                    name="CABLE Input",
                    host_api="Windows WASAPI",
                ),
            ],
            [
                audio_output.AudioEndpoint(
                    name="CABLE Input Splitter Pro",
                    host_api="Windows WASAPI",
                )
            ],
        )

        for endpoints in cases:
            with self.subTest(endpoints=endpoints), mock.patch.object(
                audio_output, "enumerate_output_endpoints", return_value=endpoints
            ):
                controller, _ = self._make_controller()
                self.assertEqual(controller.recommendedEndpointIndex, -1)

    def test_missing_saved_endpoint_is_not_recommended_and_does_not_hide_live_recommendation(self):
        saved = config.default_config()
        saved["output_endpoint_name"] = "Missing Speakers"
        saved["output_endpoint_host_api"] = "Windows WASAPI"
        config.save_config(config.config_path(config.config_root()), saved)
        live_endpoint = audio_output.AudioEndpoint(
            name="CABLE Input",
            host_api="Windows WASAPI",
        )

        with mock.patch.object(
            audio_output,
            "enumerate_output_endpoints",
            return_value=[live_endpoint],
        ):
            controller, _ = self._make_controller()

        self.assertEqual(controller.selectedEndpointIndex, 0)
        self.assertEqual(controller.recommendedEndpointIndex, 1)
        self.assertIn("Missing Speakers", controller.endpointOptions[0])
        self.assertEqual(
            controller.endpointOptions[1],
            settings_ui._endpoint_display(live_endpoint),
        )

    def test_photo_available_and_source_are_consistent(self):
        controller, _ = self._make_controller()
        # This repository ships Resources/RC003-remote-photo.png, so this
        # should be true in every real checkout - but the assertion is
        # written to hold either way (never a stretched/fake image, see
        # task DoD): availability and a non-empty source string must agree.
        self.assertEqual(controller.photoAvailable, bool(controller.photoSource))

    def test_device_selector_defaults_to_rc003_for_existing_users(self):
        controller, _ = self._make_controller()
        self.assertEqual(
            controller.deviceOptions,
            [device_catalog.profile_for(device_catalog.RC003_ID).display_name],
        )
        self.assertEqual(
            controller.selectedDeviceIndex,
            controller._DEVICE_ORDER.index(device_catalog.RC003_ID),
        )
        self.assertTrue(controller.isRc003Device)
        self.assertEqual(controller.mappingPageTitle, "按键映射")

    def test_legacy_dji_selection_falls_back_to_rc003_without_rewriting_on_open(self):
        saved = config.default_config()
        saved["selected_device_profile"] = device_catalog.DJI_MIC_2_ID
        path = config.config_path(config.config_root())
        config.save_config(path, saved)

        controller, _ = self._make_controller()

        self.assertEqual(
            controller.deviceOptions,
            [device_catalog.profile_for(device_catalog.RC003_ID).display_name],
        )
        self.assertTrue(controller.isRc003Device)
        self.assertEqual(
            config.load_config(path)["selected_device_profile"],
            device_catalog.DJI_MIC_2_ID,
        )
        self.assertFalse(controller.settingsDirty)

    def test_save_settings_persists_and_clears_error_message(self):
        controller, model = self._make_controller()
        model.setActionTextAt(model.index_of("power"), "escape")
        self.assertTrue(controller.settingsDirty)
        self.assertTrue(controller.saveSettings())
        self.assertFalse(controller.settingsDirty)
        self.assertEqual(controller.errorMessage, "")
        self.assertIn("已保存", controller.statusMessage)

        model.setActionTextAt(model.index_of("power"), "Return")
        self.assertTrue(controller.settingsDirty)
        self.assertIn("自动保存", controller.statusMessage)

    def test_mapping_edit_auto_saves_after_the_event_loop_turn(self):
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        controller, model = self._make_controller()

        model.setActionTextAt(model.index_of("power"), "ctrl+l")

        self.assertTrue(controller.mappingDirty)
        self.assertTrue(controller.canAutoSaveMappingBeforeExit())
        self._wait_for_qt(
            app,
            lambda: not controller.mappingDirty,
            "mapping edit did not auto-save",
        )
        saved = config.load_key_bindings(
            config.key_bindings_path(config.config_root())
        )
        action = key_mapping.ButtonAction.from_dict(saved["bindings"]["power"])
        self.assertEqual(action.keys, ("ctrl", "l"))
        self.assertFalse(controller.settingsDirty)
        self.assertFalse(controller.mappingAutoSaveRetryAvailable)
        self.assertIn("按键映射已自动保存", controller.statusMessage)

    def test_mapping_auto_save_coalesces_one_editor_batch(self):
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        controller, model = self._make_controller()
        power_row = model.index_of("power")

        with mock.patch.object(
            config,
            "save_settings_pair",
            wraps=config.save_settings_pair,
        ) as save_pair:
            model.setActionTextAt(power_row, "ctrl+c")
            model.setSecondaryActionTextAt(power_row, "double_click", "Escape")
            model.setSecondaryActionTextAt(power_row, "long_press", "Return")
            model.setDisplayNoteAt(power_row, "single_click", "复制")
            model.setDisplayNoteAt(power_row, "double_click", "取消")
            model.setDisplayNoteAt(power_row, "long_press", "确认")
            self._wait_for_qt(
                app,
                lambda: not controller.mappingDirty,
                "mapping editor batch did not auto-save",
            )

        save_pair.assert_called_once()

    def test_mapping_editor_only_accepts_mode_cycle_for_the_mic_tap(self):
        controller, _ = self._make_controller()

        for trigger in ("single_click", "double_click", "long_press"):
            self.assertIn("只有话筒键", controller.buttonActionValidationMessage(
                "ok", trigger, "语音模式切换", "sendinput"))
        self.assertEqual(controller.buttonActionValidationMessage(
            "mic", "single_click", "语音模式切换", "sendinput"), "")

    def test_visible_voice_order_skips_the_retired_slot(self):
        controller, _ = self._make_controller()
        controller._config["voice_key_configs"] = [
            {"id": 1, "hotkey": "rctrl"},
            {"id": 2, "plugin": "openmexia"},
            {"id": 3, "hotkey": "lalt"},
        ]
        self.assertEqual([row["id"] for row in controller._voice_key_config_rows()], [1, 3])
        controller.moveVoiceKeyConfigTo(1, 1)
        self.assertEqual([row["id"] for row in controller._voice_key_config_rows()], [3, 1])
        self.assertIsNotNone(config.voice_key_config(controller._config, 2))

    def test_failed_mapping_auto_save_keeps_the_edit_and_can_retry(self):
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        controller, model = self._make_controller()

        with mock.patch.object(
            config,
            "save_settings_pair",
            side_effect=OSError("settings file is locked"),
        ):
            model.setActionTextAt(model.index_of("power"), "ctrl+l")
            self._wait_for_qt(
                app,
                lambda: controller.mappingAutoSaveRetryAvailable,
                "failed auto-save did not expose retry",
            )

        self.assertTrue(controller.mappingDirty)
        self.assertIn("保存失败", controller.errorMessage)
        self.assertFalse(controller.canAutoSaveMappingBeforeExit())
        self.assertTrue(controller.retryMappingAutoSave())
        self._wait_for_qt(
            app,
            lambda: not controller.mappingDirty,
            "mapping retry did not save the retained edit",
        )
        self.assertEqual(controller.errorMessage, "")

    def test_mapping_auto_save_waits_for_conflicting_configuration_work(self):
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        blockers = (
            (
                "settings_save",
                lambda controller: controller._set_settings_save_busy(True),
                lambda controller: controller._set_settings_save_busy(False),
            ),
            (
                "voice_hotkey",
                lambda controller: setattr(controller, "_voice_hotkey_busy", True),
                lambda controller: setattr(controller, "_voice_hotkey_busy", False),
            ),
            (
                "channel_test",
                lambda _controller: qt_settings_app._vb_cable_test_active_event.set(),
                lambda _controller: qt_settings_app._vb_cable_test_active_event.clear(),
            ),
            (
                "bridge_launch",
                lambda controller: controller._set_bridge_launch_phase("starting"),
                lambda controller: controller._set_bridge_launch_phase("idle"),
            ),
            (
                "endpoint_preflight",
                lambda controller: setattr(controller, "_endpoint_preflight_busy", True),
                lambda controller: setattr(controller, "_endpoint_preflight_busy", False),
            ),
            (
                "driver_action",
                lambda _controller: qt_settings_app._driver_action_active_event.set(),
                lambda _controller: qt_settings_app._driver_action_active_event.clear(),
            ),
        )

        for index, (name, start, stop) in enumerate(blockers):
            with self.subTest(name=name):
                controller, model = self._make_controller()
                with mock.patch.object(
                    config,
                    "save_settings_pair",
                    wraps=config.save_settings_pair,
                ) as save_pair:
                    start(controller)
                    try:
                        model.setActionTextAt(
                            model.index_of("power"),
                            f"ctrl+{chr(ord('a') + index)}",
                        )
                        app.processEvents()
                        self.assertTrue(controller.mappingDirty)
                        save_pair.assert_not_called()
                    finally:
                        stop(controller)
                    self._wait_for_qt(
                        app,
                        lambda: not controller.mappingDirty,
                        f"mapping auto-save did not resume after {name}",
                    )
                save_pair.assert_called_once()

    def test_display_note_persists_after_save_and_reopen(self):
        controller, model = self._make_controller()
        power_row = model.index_of("power")
        model.setActionTextAt(power_row, "ctrl+c")
        model.setDisplayNoteAt(power_row, "single_click", "复制")

        self.assertTrue(controller.saveSettings())

        _, reopened_model = self._make_controller()
        self.assertEqual(
            reopened_model.to_display_note_map()["power"]["single_click"],
            "复制",
        )
        self.assertEqual(reopened_model.to_display_map()["power"], "ctrl+c")

    def test_failed_save_keeps_the_last_persisted_display_note(self):
        controller, model = self._make_controller()
        power_row = model.index_of("power")
        model.setDisplayNoteAt(power_row, "single_click", "复制")
        self.assertTrue(controller.saveSettings())

        model.setDisplayNoteAt(power_row, "single_click", "粘贴")
        with mock.patch.object(
            config,
            "save_settings_pair",
            side_effect=OSError("settings file is locked"),
        ):
            self.assertFalse(controller.saveSettings())

        persisted = config.load_key_bindings(
            config.key_bindings_path(config.config_root())
        )
        self.assertEqual(
            persisted["display_notes"]["power"]["single_click"],
            "复制",
        )

    def test_save_settings_reports_a_persistence_failure(self):
        controller, model = self._make_controller()
        model.setActionTextAt(model.index_of("power"), "ctrl+l")
        self.assertTrue(controller.settingsDirty)
        with mock.patch.object(
            config, "save_settings_pair", side_effect=OSError("settings file is locked")
        ):
            self.assertFalse(controller.saveSettings())
        self.assertTrue(controller.settingsDirty)
        self.assertIn("保存失败", controller.errorMessage)
        self.assertIn("settings file is locked", controller.errorMessage)

    def test_voice_controls_auto_save_without_clearing_mapping_edits(self):
        controller, model = self._make_controller()
        self.assertFalse(controller.settingsDirty)

        model.setSecondaryActionTextAt(
            model.index_of("power"), "long_press", "f5"
        )
        self.assertTrue(controller.settingsDirty)
        self.assertTrue(controller.saveSettings())
        self.assertFalse(controller.settingsDirty)

        controller.holdVoiceHotkeyText = "ctrl+l"
        self.assertFalse(controller.settingsDirty)
        saved = config.load_config(config.config_path(config.config_root()))
        self.assertEqual(saved["voice_hotkeys"], {"hold": "ctrl+l"})

        model.setActionTextAt(model.index_of("power"), "escape")
        self.assertTrue(controller.settingsDirty)

        # A second voice key has to exist before its hotkey can be recorded.
        controller.addVoiceKeyConfig()
        self.assertTrue(controller.settingsDirty)
        controller.setVoiceSlotHotkey(2, "ctrl+k")
        self.assertTrue(controller.settingsDirty)
        self.assertIn("按键映射正在自动保存", controller.statusMessage)
        saved = config.load_config(config.config_path(config.config_root()))
        saved_keys = {
            entry["id"]: entry["hotkey"]
            for entry in saved["voice_key_configs"]
        }
        self.assertEqual(saved_keys[2], "ctrl+k")

    def test_short_press_toggles_do_not_silently_clear_each_other(self):
        controller, _ = self._make_controller()

        controller.setVoiceCycleShortPress(True)
        saved = config.load_config(config.config_path(config.config_root()))
        self.assertIs(saved["voice_cycle_short_press"], True)

        # 短按切换模式和每条语音键的延迟补发互相独立，写其中一个不能顺手清掉
        # 另一个，否则它会永久丢失、短按彻底无响应。
        controller.setVoiceKeyConfigShortPressResend(1, True)
        saved = config.load_config(config.config_path(config.config_root()))
        self.assertIs(saved["voice_cycle_short_press"], True)
        self.assertIs(saved["voice_key_configs"][0]["short_press_resend"], True)

        controller.setVoiceCycleShortPress(False)
        controller.setVoiceKeyConfigShortPressResend(1, True)
        saved = config.load_config(config.config_path(config.config_root()))
        self.assertIs(saved["voice_key_configs"][0]["short_press_resend"], True)
        self.assertIs(saved["voice_cycle_short_press"], False)

    def test_mode_cycle_is_reserved_for_the_microphone_gesture(self):
        controller, _ = self._make_controller()
        label = "语音模式切换"
        pickers = (
            controller.primaryActionOptionsFor,
            controller.secondaryActionOptionsFor,
            controller.longPressActionOptionsFor,
        )
        for picker in pickers:
            self.assertNotIn(label, picker("power"))

        controller._config["voice_other_key_switch"] = True
        for picker in pickers:
            self.assertNotIn(label, picker("power"))

        mic_options = controller.primaryActionOptionsFor("mic")
        self.assertIn(label, mic_options)
        self.assertNotIn(label, controller.secondaryActionOptionsFor("mic"))
        self.assertNotIn(label, controller.longPressActionOptionsFor("mic"))
        self.assertIn("语音1", mic_options)
        self.assertIn("Escape", mic_options)

    def test_feedback_is_scoped_to_the_page_that_owns_the_action(self):
        controller, model = self._make_controller()

        controller.activePageIndex = 0
        controller.holdVoiceHotkeyText = "ctrl+l"
        self.assertEqual(controller.feedbackPageIndex, 2)

        controller.activePageIndex = 2
        model.setActionTextAt(model.index_of("power"), "escape")
        self.assertTrue(controller.saveSettings())
        self.assertEqual(controller.feedbackPageIndex, 1)

        opened = shell_targets.ExternalTargetResult(
            outcome=shell_targets.ExternalTargetOutcome.OPENED,
            target=shell_targets.BLUETOOTH_SETTINGS_URI,
            error="",
        )
        with mock.patch.object(
            shell_targets,
            "open_external_target",
            return_value=opened,
        ):
            controller.openBluetoothSettings()
        self.assertEqual(controller.feedbackPageIndex, 0)

        controller.activePageIndex = 0
        with mock.patch.object(
            shell_targets,
            "open_external_target",
            return_value=opened,
        ):
            controller.openMicrophonePrivacySettings()
        self.assertEqual(controller.feedbackPageIndex, 2)

    def test_output_endpoint_selection_auto_saves_without_mapping_changes(self):
        endpoints = [
            audio_output.AudioEndpoint(
                name="CABLE Input (VB-Audio Virtual Cable)",
                host_api="Windows WASAPI",
            ),
            audio_output.AudioEndpoint(
                name="Speakers",
                host_api="Windows WASAPI",
            ),
        ]
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ) as preflight:
            controller, _ = self._make_controller()
            self.assertFalse(controller.settingsDirty)
            controller.selectedEndpointIndex = 0

        self.assertFalse(controller.settingsDirty)
        preflight.assert_called_once_with(
            "CABLE Input (VB-Audio Virtual Cable)",
            "Windows WASAPI",
            cancel_event=mock.ANY,
        )
        cancel_event = preflight.call_args.kwargs["cancel_event"]
        self.assertFalse(cancel_event.is_set())
        controller._application_exit_intent.set()
        self.assertTrue(cancel_event.is_set())
        controller._application_exit_intent.clear()
        saved = config.load_config(config.config_path(config.config_root()))
        self.assertEqual(
            saved["output_endpoint_name"],
            "CABLE Input (VB-Audio Virtual Cable)",
        )

    def test_changing_a_saved_endpoint_does_not_leave_settings_dirty(self):
        saved = config.default_config()
        saved["output_endpoint_name"] = "Old Output"
        saved["output_endpoint_host_api"] = "Windows WASAPI"
        config.save_config(config.config_path(config.config_root()), saved)
        endpoints = [
            audio_output.AudioEndpoint(
                name="Old Output",
                host_api="Windows WASAPI",
            ),
            audio_output.AudioEndpoint(
                name="New Output",
                host_api="Windows WASAPI",
            ),
        ]
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ):
            controller, _ = self._make_controller()
            controller.selectedEndpointIndex = controller.endpointOptions.index(
                settings_ui._endpoint_display(endpoints[1])
            )

        self.assertFalse(controller.settingsDirty)
        persisted = config.load_config(config.config_path(config.config_root()))
        self.assertEqual(persisted["output_endpoint_name"], "New Output")

    def test_output_endpoint_auto_save_failure_keeps_the_saved_selection(self):
        endpoints = [
            audio_output.AudioEndpoint(
                name="CABLE Input",
                host_api="Windows WASAPI",
            )
        ]
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ):
            controller, _ = self._make_controller()

        with mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ), mock.patch.object(
            config, "save_config", side_effect=OSError("disk full")
        ):
            controller.selectedEndpointIndex = 0

        self.assertEqual(controller.selectedEndpointIndex, -1)
        self.assertIn("输出端点保存失败", controller.errorMessage)

    def test_async_save_does_not_overwrite_an_edit_made_during_preflight(self):
        saved_config = config.default_config()
        saved_config["output_endpoint_name"] = "CABLE Input"
        saved_config["output_endpoint_host_api"] = "Windows WASAPI"
        config.save_config(config.config_path(config.config_root()), saved_config)
        saved_bindings = config.default_key_bindings()
        saved_bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ESCAPE,
        ).to_dict()
        config.save_key_bindings(
            config.key_bindings_path(config.config_root()),
            saved_bindings,
        )
        endpoint = audio_output.AudioEndpoint(
            name="CABLE Input",
            host_api="Windows WASAPI",
        )
        deferred = []

        def runner(target, name):
            if name == "audio-endpoint-preflight":
                deferred.append(target)
            else:
                target()

        with mock.patch.object(
            audio_output,
            "enumerate_output_endpoints",
            return_value=[endpoint],
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ), mock.patch.object(config, "save_settings_pair") as save_pair:
            model = self.Model()
            controller = self._new_controller(
                model,
                background_task_runner=runner,
            )
            model.setActionTextAt(
                model.index_of("mic"),
                settings_ui._VOICE_HOLD_DISPLAY,
            )
            completion = []

            self.assertTrue(controller._save(completion=completion.append))
            self.assertTrue(controller.settingsSaveBusy)
            self.assertEqual(len(deferred), 1)

            model.setActionTextAt(model.index_of("power"), "f5")
            deferred.pop()()

        save_pair.assert_not_called()
        self.assertEqual(model.to_display_map()["power"], "f5")
        self.assertTrue(controller.settingsDirty)
        self.assertFalse(controller.settingsSaveBusy)
        self.assertEqual(completion, [False])
        self.assertIn("避免覆盖新修改", controller.errorMessage)

    def test_restore_defaults_marks_unsaved_changes(self):
        controller, _ = self._make_controller()
        self.assertFalse(controller.settingsDirty)

        controller.restoreDefaults()

        self.assertTrue(controller.settingsDirty)
        self.assertIn("尚未保存", controller.statusMessage)

    def test_legacy_toggle_error_uses_the_chinese_button_name(self):
        config_file = config.config_path(config.config_root())
        config_file.parent.mkdir(parents=True, exist_ok=True)
        config_file.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "voice_trigger_mode": "toggle",
                    "voice_hotkey": "lalt+space",
                    "voice_hotkeys": {
                        "toggle": "lalt+space",
                        "hold": "ralt+space",
                    },
                }
            ),
            encoding="utf-8",
        )
        bindings = config.default_key_bindings()
        bindings["bindings"]["mic"] = {"kind": "voice_toggle", "keys": []}
        config.save_key_bindings(
            config.key_bindings_path(config.config_root()), bindings
        )

        controller, _ = self._make_controller()

        self.assertTrue(controller.settingsDirty)
        self.assertFalse(controller.saveSettings())
        self.assertIn("「话筒键」映射无效", controller.errorMessage)
        self.assertNotIn("「mic」", controller.errorMessage)
        self.assertTrue(controller.settingsDirty)

    def test_recorded_hold_hotkey_and_slot_one_persist_through_general_save(self):
        controller, _model = self._make_controller()
        controller.addVoiceKeyConfig()
        controller.setVoiceKeyConfigHotkey(2, "ralt")
        self.assertTrue(controller._update_and_persist_hold_voice_hotkey("ctrl+l"))
        self.assertEqual(controller._voice_slot_hotkeys[1], "ctrl+l")
        self.assertEqual(controller._voice_slot_hotkeys[2], "ralt")
        self.assertTrue(controller.saveSettings(), controller.errorMessage)
        saved = config.load_config(config.config_path(controller._config_root))
        self.assertEqual(saved["voice_hotkey"], "ctrl+l")
        self.assertEqual(saved["voice_hotkeys"]["hold"], "ctrl+l")
        self.assertEqual(saved["voice_slot_hotkeys"]["1"], "ctrl+l")
        entries = {entry["id"]: entry for entry in saved["voice_key_configs"]}
        self.assertEqual(entries[1]["hotkey"], "ctrl+l")
        self.assertEqual(entries[2]["hotkey"], "ralt")
        self.assertEqual(saved["voice_slot_hotkeys"]["2"], "ralt")

    def test_hold_hotkey_save_failure_keeps_in_memory_and_disk_state(self):
        controller, _model = self._make_controller()
        controller.addVoiceKeyConfig()
        controller.setVoiceKeyConfigHotkey(2, "ralt")
        path = config.config_path(controller._config_root)
        before_disk = path.read_bytes()
        before_slots = dict(controller._voice_slot_hotkeys)
        before_hotkey = controller.holdVoiceHotkeyText
        with mock.patch.object(config, "save_config_and_load", side_effect=OSError("test")):
            self.assertFalse(controller._update_and_persist_hold_voice_hotkey("ctrl+l"))
        self.assertEqual(controller.holdVoiceHotkeyText, before_hotkey)
        self.assertEqual(controller._voice_slot_hotkeys, before_slots)
        self.assertEqual(path.read_bytes(), before_disk)

    def test_general_save_takes_slot_one_from_the_hold_editor(self):
        controller, _model = self._make_controller()
        controller._voice_hotkey = "ctrl+l"
        controller._voice_slot_hotkeys[1] = "rctrl"
        controller._voice_slot_hotkeys[2] = "ralt"
        with mock.patch.object(settings_ui, "build_save_model", wraps=settings_ui.build_save_model) as build:
            self.assertTrue(controller.saveSettings(), controller.errorMessage)
        self.assertEqual(build.call_args.kwargs["voice_slot_hotkeys"], {"1": "ctrl+l", "2": "ralt"})
        saved = config.load_config(config.config_path(controller._config_root))
        self.assertEqual(config.voice_key_configs(saved)[0]["hotkey"], "ctrl+l")
        self.assertEqual(saved["voice_slot_hotkeys"]["1"], "ctrl+l")

    def test_connected_voice_tray_badge_is_not_generated(self):
        controller, _model = self._make_controller()
        controller._config_root.mkdir(parents=True, exist_ok=True)
        leftover = controller._config_root / "voice-tray-badge-99.png"
        leftover.write_bytes(b"leftover-badge")
        controller._voice_tray_active_slot = 1
        controller._voice_tray_badge_enabled = True
        with (
            mock.patch.object(controller, "_tray_icon_state", return_value="connected"),
            mock.patch.object(config, "voice_key_badge", return_value={
                "display": "A", "glyph": "", "color": "", "bg": "dark",
            }),
        ):
            controller._refresh_voice_tray_badge()
            destination = controller._voice_tray_badge_path()
            self.assertEqual(destination.parent, controller._config_root)
            self.assertFalse(destination.is_file())
            self.assertFalse(leftover.exists())
            self.assertFalse(list(controller._config_root.glob("voice-tray-badge-*.png")))
            source = controller._tray_icon_source()
            self.assertFalse(source.endswith("voice-tray-badge-99.png"))
            self.assertNotIn("voice-tray-badge-", source)

    def test_save_settings_uses_hold_to_talk_on_the_mic_button(self):
        controller, model = self._make_controller()
        controller.setVoiceKeyConfigHotkey(1, "ctrl+l")
        model.setActionTextAt(
            model.index_of("mic"),
            settings_ui._VOICE_HOLD_DISPLAY,
        )

        self.assertTrue(controller.saveSettings())

        saved = config.load_config(config.config_path(controller._config_root))
        self.assertNotIn("voice_trigger_mode", saved)
        self.assertEqual(saved["voice_hotkey"], "ctrl+l")
        self.assertEqual(saved["voice_hotkeys"], {"hold": "ctrl+l"})
        saved_bindings = config.load_key_bindings(
            config.key_bindings_path(controller._config_root)
        )
        self.assertEqual(saved_bindings["bindings"]["mic"]["kind"], "voice_hold")

    def test_legacy_generic_voice_mapping_saves_as_explicit_selected_mode(self):
        saved_config = config.default_config()
        saved_config["voice_trigger_mode"] = "hold"
        saved_config["voice_hotkey"] = "ctrl+l"
        saved_config["voice_hotkeys"]["hold"] = "ctrl+l"
        config.save_config(config.config_path(config.config_root()), saved_config)
        saved_bindings = config.default_key_bindings()
        saved_bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.VOICE
        ).to_dict()
        config.save_key_bindings(
            config.key_bindings_path(config.config_root()),
            saved_bindings,
        )

        controller, model = self._make_controller()

        mic_index = model.index(model.index_of("mic"), 0)
        self.assertEqual(
            model.data(mic_index, model.ActionTextRole),
            settings_ui._VOICE_HOLD_DISPLAY,
        )
        self.assertTrue(controller.saveSettings())
        reloaded = config.load_key_bindings(
            config.key_bindings_path(config.config_root())
        )
        self.assertEqual(reloaded["bindings"]["mic"]["kind"], "voice_hold")

    def test_mic_ordinary_primary_and_secondary_actions_persist_and_reload(self):
        controller, model = self._make_controller()
        mic_row = model.index_of("mic")
        model.setActionTextAt(mic_row, "Escape")
        model.setSecondaryActionTextAt(mic_row, "double_click", "f5")
        model.setSecondaryActionTextAt(mic_row, "long_press", "系统音量 +")

        self.assertTrue(controller.saveSettings())

        reloaded_controller, reloaded_model = self._make_controller()
        del reloaded_controller
        mic_index = reloaded_model.index(reloaded_model.index_of("mic"), 0)
        self.assertEqual(reloaded_model.data(mic_index, reloaded_model.ActionTextRole), "Escape")
        self.assertEqual(reloaded_model.data(mic_index, reloaded_model.DoubleClickTextRole), "F5")
        self.assertEqual(
            reloaded_model.data(mic_index, reloaded_model.LongPressTextRole),
            "系统音量 +",
        )

    def test_zero_voice_mapping_skips_audio_endpoint_preflight(self):
        saved_config = config.default_config()
        saved_config["output_endpoint_name"] = "Missing CABLE Input"
        saved_config["output_endpoint_host_api"] = "Windows WASAPI"
        config.save_config(config.config_path(config.config_root()), saved_config)

        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=[]
        ):
            controller, model = self._make_controller()
        model.setActionTextAt(model.index_of("mic"), "Escape")
        controller.setVoiceKeyConfigHotkey(1, "")

        with mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
            side_effect=AssertionError("preflight must be skipped without voice"),
        ) as preflight:
            self.assertTrue(controller.saveSettings())

        preflight.assert_not_called()
        saved = config.load_config(config.config_path(config.config_root()))
        self.assertEqual(saved["voice_hotkeys"], {"hold": ""})

    def test_save_settings_with_invalid_hotkey_fails_and_reports_error(self):
        controller, _ = self._make_controller()
        controller._voice_hotkey = "ctrl"
        controller._voice_slot_hotkeys[1] = "ctrl"
        self.assertFalse(controller.saveSettings())
        self.assertNotEqual(controller.errorMessage, "")

    def test_save_and_launch_never_launches_when_save_fails(self):
        controller, _ = self._make_controller()
        controller._voice_hotkey = "ctrl"
        controller._voice_slot_hotkeys[1] = "ctrl"
        with mock.patch.object(bridge_launcher, "start_bridge_launch") as fake_launch:
            controller.saveAndLaunch()
            self.assertEqual(controller.bridgeLaunchPhase, "saving")
            self.assertTrue(controller.bridgeLaunchBusy)
            self._continue_save_and_launch(controller)
        fake_launch.assert_not_called()
        self.assertEqual(controller.bridgeLaunchPhase, "failed")
        self.assertFalse(controller.bridgeLaunchBusy)
        self.assertIn("保存未完成", controller.launchStatusText)

    def test_save_and_launch_waits_for_async_endpoint_preflight(self):
        controller, _ = self._make_controller()
        completions = []
        controller._save = lambda completion=None: (
            completions.append(completion) or True
        )
        controller._start_bridge_process = mock.Mock()

        controller.saveAndLaunch()
        self._continue_save_and_launch(controller)

        controller._start_bridge_process.assert_not_called()
        self.assertEqual(controller.bridgeLaunchPhase, "saving")
        completions[0](True)
        controller._start_bridge_process.assert_called_once_with()

    def test_save_and_launch_launches_and_reports_started_when_save_succeeds(self):
        controller, _ = self._make_controller()
        fake_result = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.STARTED, command=("exe",), pid=4321
        )
        with mock.patch.object(
            bridge_launcher, "start_bridge_launch", return_value=fake_result
        ) as start_launch, mock.patch.object(
            bridge_launcher,
            "launch_bridge",
            side_effect=AssertionError("GUI must not call the blocking launch wrapper"),
        ):
            controller.saveAndLaunch()
            self.assertEqual(controller.bridgeLaunchPhase, "saving")
            self.assertFalse(start_launch.called)
            self._continue_save_and_launch(controller)
        self.assertTrue(controller.bridgeRunning)
        self.assertFalse(controller.bridgeConnected)
        self.assertEqual(controller.bridgeLaunchPhase, "waiting")
        self.assertIn("服务运行中", controller.launchStatusText)
        self.assertIn("约 1 分钟", controller.launchStatusText)
        self.assertNotIn("已连接", controller.launchStatusText)

        controller.refreshBridgeState()

        self.assertFalse(controller.bridgeRunning)
        self.assertEqual(controller.bridgeLaunchPhase, "failed")
        self.assertIn("服务已退出", controller.launchStatusText)

    def test_device_page_start_bridge_does_not_save_unrelated_dirty_edits(self):
        controller, model = self._make_controller(selected_remote=True)
        model.setActionTextAt(model.index_of("power"), "f5")
        callbacks = []
        fake_result = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.STARTED,
            command=("exe",),
            pid=4321,
        )

        with mock.patch.object(controller, "_save") as save, mock.patch.object(
            bridge_launcher, "start_bridge_launch", return_value=fake_result
        ), mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            controller.startBridge()
            self.assertEqual(controller.bridgeLaunchPhase, "starting")
            self.assertEqual(len(callbacks), 1)
            callbacks.pop()()

        save.assert_not_called()
        self.assertEqual(callbacks, [])
        self.assertTrue(controller.settingsDirty)
        self.assertTrue(controller.bridgeRunning)
        self.assertEqual(controller.bridgeLaunchPhase, "waiting")
        self.assertFalse(controller.bridgeRestartRecommended)
        self.assertEqual(controller.rawInputState, "unknown")
        self.assertEqual(controller.hidTapState, "unknown")

    def test_start_bridge_double_press_queues_only_one_launch(self):
        controller, _ = self._make_controller(selected_remote=True)
        callbacks = []
        fake_result = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.STARTED,
            command=("exe",),
            pid=4321,
        )
        with mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ), mock.patch.object(
            bridge_launcher,
            "start_bridge_launch",
            return_value=fake_result,
        ) as start_launch:
            controller.startBridge()
            controller.startBridge()

            self.assertEqual(controller.bridgeLaunchPhase, "starting")
            self.assertEqual(len(callbacks), 1)
            callbacks.pop()()

        start_launch.assert_called_once_with()

    def test_external_bridge_request_starts_the_existing_desktop_process_once(self):
        controller, _ = self._make_controller()
        single_instance.write_bridge_start_request(
            controller._config_root,
            session_scoped=True,
        )

        with mock.patch.object(
            controller,
            "_refresh_bridge_status",
            return_value=False,
        ), mock.patch.object(controller, "startBridge") as start_bridge:
            controller.refreshBridgeState()
            controller.refreshBridgeState()

        start_bridge.assert_called_once_with()

    def test_external_application_exit_request_preempts_bridge_refresh_once(self):
        controller, _ = self._make_controller()
        single_instance.write_application_exit_request(
            controller._config_root,
            request_id="handoff-request",
            session_scoped=True,
        )
        single_instance.write_bridge_start_request(
            controller._config_root,
            session_scoped=True,
        )
        exit_requests = []
        controller.maintenanceExitRequested.connect(
            lambda: exit_requests.append(True)
        )

        with mock.patch.object(
            controller,
            "_refresh_bridge_status",
        ) as refresh_status:
            controller.refreshBridgeState()

        self.assertEqual(exit_requests, [True])
        refresh_status.assert_not_called()
        self.assertFalse(
            single_instance.consume_application_exit_request(
                controller._config_root
            )
        )
        self.assertFalse(
            single_instance.consume_bridge_start_request(
                controller._config_root,
                session_scoped=True,
            )
        )

    def test_external_window_restore_request_uses_the_qml_restore_signal(self):
        controller, _ = self._make_controller()
        controller._settings_window_hwnd = 4321
        restore_requests = []
        controller.windowRestoreRequested.connect(
            lambda: restore_requests.append(True)
        )

        with mock.patch.object(
            single_instance,
            "consume_settings_window_restore_request",
            return_value=True,
        ) as restore_request:
            controller.pollWindowRestoreRequest()

        restore_request.assert_called_once_with(4321)
        self.assertEqual(restore_requests, [True])

    def test_window_exit_signal_uses_the_normal_full_exit_flow(self):
        controller, _ = self._make_controller()
        controller._settings_window_hwnd = 4321
        exit_requests = []
        controller.maintenanceExitRequested.connect(
            lambda: exit_requests.append(True)
        )

        with mock.patch.object(
            single_instance,
            "consume_settings_window_exit_request",
            return_value=731,
        ) as window_request, mock.patch.object(
            single_instance,
            "consume_and_acknowledge_application_exit_request",
        ) as file_request:
            controller.refreshBridgeState()

        window_request.assert_called_once_with(4321)
        file_request.assert_not_called()
        self.assertEqual(exit_requests, [True])
        self.assertTrue(controller._maintenance_exit_pending)
        self.assertIsNone(controller._maintenance_exit_request.request_id)
        self.assertEqual(controller._maintenance_exit_request.window_token, 731)

    def test_maintenance_exit_cancels_an_async_window_hide(self):
        controller, _ = self._make_controller()
        controller._settings_window_hwnd = 4321
        controller._window_hide_requested = True
        controller._input_cleanup_requested = True
        input_ready = []
        hide_ready = []
        controller.inputCleanupReady.connect(lambda: input_ready.append(True))
        controller.windowHideReady.connect(lambda: hide_ready.append(True))

        with mock.patch.object(
            single_instance,
            "consume_settings_window_exit_request",
            return_value=731,
        ), mock.patch.object(
            controller,
            "_get_input_capture_in_use",
            return_value=False,
        ):
            controller.refreshBridgeState()
            controller._after_input_operation_change()

        self.assertFalse(controller._window_hide_requested)
        self.assertEqual(input_ready, [True])
        self.assertEqual(hide_ready, [])

    def test_cancelled_window_exit_signal_returns_its_token(self):
        controller, _ = self._make_controller()
        controller._settings_window_hwnd = 4321

        with mock.patch.object(
            single_instance,
            "consume_settings_window_exit_request",
            return_value=731,
        ), mock.patch.object(
            single_instance,
            "publish_settings_window_exit_rejection",
            return_value=True,
        ) as reject:
            controller.refreshBridgeState()
            controller.cancelPendingMaintenanceExit()

        reject.assert_called_once_with(4321, 731)
        self.assertFalse(controller._maintenance_exit_pending)

    def test_pending_exit_is_not_replaced_until_the_first_request_is_cancelled(self):
        controller, _ = self._make_controller()
        controller._settings_window_hwnd = 4321
        second_request = single_instance.ApplicationExitRequest(
            "second-request",
            session_scoped=True,
        )

        with mock.patch.object(
            single_instance,
            "consume_settings_window_exit_request",
            side_effect=(731, None),
        ) as window_request, mock.patch.object(
            single_instance,
            "consume_and_acknowledge_application_exit_request",
            return_value=second_request,
        ) as file_request, mock.patch.object(
            single_instance,
            "publish_settings_window_exit_rejection",
            return_value=True,
        ):
            controller.refreshBridgeState()
            first_request = controller._maintenance_exit_request
            controller.refreshBridgeState()

            self.assertIs(controller._maintenance_exit_request, first_request)
            self.assertEqual(window_request.call_count, 1)
            file_request.assert_not_called()

            controller.cancelPendingMaintenanceExit()
            controller.refreshBridgeState()

        self.assertEqual(window_request.call_count, 2)
        file_request.assert_called_once_with(controller._config_root)
        self.assertIs(controller._maintenance_exit_request, second_request)

    def test_exit_in_progress_never_consumes_a_second_exit_request(self):
        blockers = (
            (
                "request retained",
                lambda controller: setattr(
                    controller,
                    "_maintenance_exit_request",
                    single_instance.ApplicationExitRequest(
                        "active-request",
                        session_scoped=True,
                    ),
                ),
            ),
            (
                "exit requested",
                lambda controller: setattr(
                    controller, "_application_exit_requested", True
                ),
            ),
            (
                "exit confirmed",
                lambda controller: setattr(
                    controller, "_application_exit_confirmed", True
                ),
            ),
            (
                "exit intent",
                lambda controller: controller._application_exit_intent.set(),
            ),
        )

        for label, block in blockers:
            with self.subTest(label=label):
                controller, _ = self._make_controller()
                block(controller)
                with mock.patch.object(
                    single_instance,
                    "consume_settings_window_exit_request",
                ) as window_request, mock.patch.object(
                    single_instance,
                    "consume_and_acknowledge_application_exit_request",
                ) as file_request, mock.patch.object(
                    single_instance,
                    "consume_bridge_start_request",
                    return_value=False,
                ) as bridge_request, mock.patch.object(
                    controller,
                    "_refresh_bridge_status",
                ) as refresh_status:
                    controller.refreshBridgeState()

                window_request.assert_not_called()
                file_request.assert_not_called()
                bridge_request.assert_called_once_with(
                    controller._config_root,
                    session_scoped=True,
                )
                refresh_status.assert_not_called()

    def test_session_request_probe_failure_does_not_break_periodic_refresh(self):
        controller, _ = self._make_controller()

        with mock.patch.object(
            single_instance,
            "consume_and_acknowledge_application_exit_request",
            side_effect=single_instance.SingleInstanceUnavailableError(
                "session unavailable"
            ),
        ), mock.patch.object(
            single_instance,
            "consume_bridge_start_request",
            side_effect=single_instance.SingleInstanceUnavailableError(
                "session unavailable"
            ),
        ):
            controller.refreshBridgeState()

        self.assertFalse(controller._maintenance_exit_pending)

    def test_cancelled_external_exit_notifies_the_waiting_copy(self):
        controller, _ = self._make_controller()
        single_instance.write_application_exit_request(
            controller._config_root,
            request_id="handoff-request",
            session_scoped=True,
        )

        controller.refreshBridgeState()
        self.assertTrue(controller._maintenance_exit_pending)
        self.assertEqual(
            controller._maintenance_exit_request.request_id,
            "handoff-request",
        )
        self.assertTrue(controller._maintenance_exit_request.session_scoped)

        controller.cancelPendingMaintenanceExit()

        self.assertFalse(controller._maintenance_exit_pending)
        self.assertIsNone(controller._maintenance_exit_request)
        self.assertTrue(
            single_instance.application_exit_request_rejected(
                controller._config_root,
                "handoff-request",
                session_scoped=True,
            )
        )

    def test_failed_save_rejects_an_external_exit_request(self):
        controller, _ = self._make_controller()
        single_instance.write_application_exit_request(
            controller._config_root,
            request_id="handoff-request",
            session_scoped=True,
        )
        controller.refreshBridgeState()
        completions = []
        controller._save = lambda completion=None: (
            completions.append(completion) or True
        )

        controller.saveSettingsAndExit()
        completions[0](False)

        self.assertTrue(
            single_instance.application_exit_request_rejected(
                controller._config_root,
                "handoff-request",
                session_scoped=True,
            )
        )

    def test_external_exit_blocks_an_already_queued_bridge_start_until_cancelled(self):
        controller, _ = self._make_controller()
        controller._start_bridge_requested = True
        single_instance.write_application_exit_request(
            controller._config_root,
            request_id="handoff-request",
            session_scoped=True,
        )

        with mock.patch.object(
            controller,
            "_refresh_bridge_status",
            return_value=False,
        ) as refresh_status, mock.patch.object(
            controller, "startBridge"
        ) as start_bridge:
            controller.refreshBridgeState()
            single_instance.write_bridge_start_request(
                controller._config_root,
                session_scoped=True,
            )
            controller.refreshBridgeState()

        start_bridge.assert_not_called()
        refresh_status.assert_not_called()
        self.assertTrue(controller._maintenance_exit_pending)
        self.assertFalse(controller._start_bridge_requested)
        self.assertFalse(
            single_instance.consume_bridge_start_request(
                controller._config_root,
                session_scoped=True,
            )
        )

        with mock.patch("PySide6.QtCore.QTimer.singleShot") as single_shot:
            controller.startBridge()

        single_shot.assert_not_called()

        controller.cancelPendingMaintenanceExit()

        self.assertFalse(controller._maintenance_exit_pending)

    def test_maintenance_exit_pending_blocks_every_bridge_start_path(self):
        controller, _ = self._make_controller()
        controller._maintenance_exit_pending = True
        controller._start_bridge_requested = True
        controller._launch_bridge_on_app_start = True
        controller._set_bridge_running(True)

        with mock.patch.object(controller, "_begin_bridge_restart") as restart:
            controller.startBridgeOnApplicationStart()
        restart.assert_not_called()

        with mock.patch.object(
            qt_settings_app.bridge_control_windows,
            "request_bridge_exit",
        ) as request_exit:
            controller.restartBridge()
        request_exit.assert_not_called()

        controller._set_bridge_launch_phase("starting")
        with mock.patch.object(
            bridge_launcher,
            "start_bridge_launch",
        ) as start_launch:
            controller._start_bridge_process()
        start_launch.assert_not_called()
        self.assertEqual(controller.bridgeLaunchPhase, "idle")

        with mock.patch("PySide6.QtCore.QTimer.singleShot") as single_shot:
            controller.startBridge()
        single_shot.assert_not_called()

    def test_start_bridge_rejects_output_configuration_work(self):
        blockers = (
            (
                "endpoint_preflight",
                lambda controller: setattr(controller, "_endpoint_preflight_busy", True),
                lambda controller: setattr(controller, "_endpoint_preflight_busy", False),
            ),
            (
                "driver_action",
                lambda controller: qt_settings_app._driver_action_active_event.set(),
                lambda controller: qt_settings_app._driver_action_active_event.clear(),
            ),
        )

        for name, start, stop in blockers:
            with self.subTest(name=name):
                controller, _ = self._make_controller(selected_remote=True)
                start(controller)
                try:
                    with mock.patch("PySide6.QtCore.QTimer.singleShot") as single_shot:
                        controller.startBridge()
                finally:
                    stop(controller)

                single_shot.assert_not_called()
                self.assertEqual(controller.bridgeLaunchPhase, "idle")
                self.assertIn("输出端点正在处理", controller.errorMessage)

    def test_queued_bridge_start_is_cancelled_after_exit_confirmation(self):
        controller, _ = self._make_controller(selected_remote=True)
        callbacks = []
        ready = []
        controller.applicationExitReady.connect(lambda: ready.append(True))
        with mock.patch(
            "PySide6.QtCore.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ), mock.patch.object(
            bridge_launcher,
            "start_bridge_launch",
        ) as start_launch:
            controller.startBridge()
            self.assertEqual(len(callbacks), 1)

            controller.requestApplicationExit()
            self.assertEqual(ready, [True])
            self.assertTrue(controller.applicationExitConfirmed)
            callbacks.pop()()

        start_launch.assert_not_called()
        self.assertEqual(controller.bridgeLaunchPhase, "idle")

    def test_external_bridge_winning_launch_race_gets_one_automatic_handoff(self):
        controller, _ = self._make_controller()
        bridge_result = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.ALREADY_RUNNING,
            command=("in-process",),
            exit_code=bridge_launcher.ALREADY_RUNNING_EXIT_CODE,
        )

        with mock.patch.object(
            bridge_launcher,
            "in_process_bridge_running",
            return_value=False,
        ), mock.patch.object(
            controller,
            "_begin_bridge_restart",
        ) as restart, mock.patch.object(
            controller,
            "_sync_bridge_connection_status",
        ) as sync_status:
            controller._finish_bridge_launch(bridge_result)
            controller._finish_bridge_launch(bridge_result)

        restart.assert_called_once_with(
            automatic=True,
            allow_active_voice=True,
        )
        sync_status.assert_not_called()
        self.assertTrue(controller.bridgeRunning)
        self.assertTrue(controller.bridgeRestartRecommended)
        self.assertEqual(controller.bridgeLaunchPhase, "failed")
        self.assertIn("完全退出旧版", controller.launchStatusText)

    def test_pending_launch_stays_in_starting_until_poll_finishes(self):
        controller, _ = self._make_controller()
        pending = bridge_launcher.PendingBridgeLaunch(
            command=("exe",),
            process=object(),
            pid=4321,
            checks_remaining=3,
        )
        started = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.STARTED,
            command=("exe",),
            pid=4321,
        )
        with mock.patch.object(
            bridge_launcher, "start_bridge_launch", return_value=pending
        ), mock.patch.object(
            bridge_launcher, "poll_bridge_launch", side_effect=[None, started]
        ) as poll_launch:
            controller.saveAndLaunch()
            self._continue_save_and_launch(controller)
            self.assertEqual(controller.bridgeLaunchPhase, "starting")
            self.assertTrue(controller.bridgeLaunchBusy)
            controller.pollBridgeLaunch()
            self.assertEqual(controller.bridgeLaunchPhase, "starting")
            controller.pollBridgeLaunch()

        self.assertEqual(poll_launch.call_count, 2)
        self.assertEqual(controller.bridgeLaunchPhase, "waiting")
        self.assertFalse(controller.bridgeLaunchBusy)

    def test_new_bridge_ignores_a_stopped_bridge_status_file(self):
        controller, _ = self._make_controller()
        bridge_runtime_status.publish_status(
            controller._config_root,
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=9876,
            identity=controller._current_runtime_identity,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.READY.value,
            voice_key_physicalizer_state="ready",
        )
        started = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.STARTED,
            command=("in-process",),
            pid=os.getpid(),
        )
        controller._set_bridge_launch_phase("starting")

        with mock.patch.object(
            bridge_launcher,
            "in_process_bridge_running",
            return_value=False,
        ), mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=False,
        ), mock.patch.object(
            bridge_launcher,
            "start_bridge_launch",
            return_value=started,
        ):
            controller._start_bridge_process()

        self.assertIsNone(
            bridge_runtime_status.read_status(controller._config_root)
        )
        self.assertTrue(controller.bridgeRunning)
        self.assertFalse(controller.bridgeConnected)
        self.assertEqual(controller.bridgeLaunchPhase, "waiting")
        self.assertFalse(controller.bridgeRestartRecommended)
        self.assertEqual(controller.rawInputState, "unknown")
        self.assertEqual(controller.hidTapState, "unknown")
        self.assertEqual(controller.voiceKeyPhysicalizerState, "unknown")

    def test_bridge_does_not_start_when_its_stale_status_cannot_be_cleared(self):
        controller, _ = self._make_controller()
        bridge_runtime_status.publish_status(
            controller._config_root,
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=9876,
            identity=controller._current_runtime_identity,
        )
        controller._set_bridge_launch_phase("starting")

        with mock.patch.object(
            bridge_launcher,
            "in_process_bridge_running",
            return_value=False,
        ), mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=False,
        ), mock.patch.object(
            bridge_runtime_status,
            "clear_status",
            side_effect=OSError("simulated cleanup failure"),
        ), mock.patch.object(
            bridge_launcher,
            "start_bridge_launch",
        ) as start_launch:
            controller._start_bridge_process()

        start_launch.assert_not_called()
        self.assertFalse(controller.bridgeRunning)
        self.assertEqual(controller.bridgeLaunchPhase, "failed")
        self.assertTrue(controller.bridgeRestartRecommended)
        self.assertIn("完全退出", controller.launchStatusText)

    def test_bridge_does_not_start_when_mutex_status_cannot_be_queried(self):
        for error in (
            single_instance.SingleInstanceUnavailableError("status unavailable"),
            single_instance.MutexCleanupError("close failed"),
        ):
            with self.subTest(error=type(error).__name__):
                controller, _ = self._make_controller()
                bridge_runtime_status.publish_status(
                    controller._config_root,
                    bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
                    pid=9876,
                    identity=controller._current_runtime_identity,
                )
                controller._set_bridge_launch_phase("starting")

                with mock.patch.object(
                    bridge_launcher,
                    "in_process_bridge_running",
                    return_value=False,
                ), mock.patch.object(
                    qt_settings_app.single_instance,
                    "bridge_instance_running",
                    side_effect=error,
                ), mock.patch.object(
                    bridge_launcher,
                    "start_bridge_launch",
                ) as start_launch:
                    controller._start_bridge_process()

                start_launch.assert_not_called()
                self.assertFalse(controller.bridgeRunning)
                self.assertEqual(controller.bridgeLaunchPhase, "failed")
                self.assertTrue(controller.bridgeRestartRecommended)
                self.assertIn("完全退出", controller.launchStatusText)

    def test_failed_launch_keeps_the_bridge_warning_active(self):
        controller, _ = self._make_controller()
        fake_result = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.LAUNCH_FAILED,
            command=("exe",),
            error="missing executable",
        )

        with mock.patch.object(
            bridge_launcher, "start_bridge_launch", return_value=fake_result
        ):
            controller.saveAndLaunch()
            self._continue_save_and_launch(controller)

        self.assertFalse(controller.bridgeRunning)
        self.assertIn("启动失败", controller.launchStatusText)

        launch_text = controller.launchStatusText
        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            side_effect=single_instance.SingleInstanceUnavailableError(
                "status unavailable"
            ),
        ):
            controller.refreshBridgeState()

        self.assertFalse(controller.bridgeRunning)
        self.assertEqual(controller.launchStatusText, launch_text)

    def test_restore_defaults_resets_voice_settings_and_mic_mapping(self):
        controller, model = self._make_controller()
        controller.holdVoiceHotkeyText = "ctrl+l"
        mic_row = model.index_of("mic")
        hold_trigger = key_mapping.ButtonTrigger.LONG_PRESS.value
        model.setActionTextAt(mic_row, "Escape")
        model.setSecondaryActionTextAt(mic_row, hold_trigger, "Escape")
        controller.restoreDefaults()
        self.assertEqual(controller.holdVoiceHotkeyText, config.DEFAULT_VOICE_HOTKEY)
        self.assertEqual(model.to_display_map()["mic"], "语音模式切换")
        self.assertEqual(
            model.to_secondary_display_map()["mic"][hold_trigger],
            settings_ui._VOICE_HOLD_DISPLAY,
        )

    def test_select_button_updates_both_the_controller_and_the_model(self):
        controller, model = self._make_controller()
        controller.selectButton("power")
        self.assertEqual(controller.selectedButtonId, "power")
        self.assertEqual(model.selected_button_id(), "power")

    def test_real_key_detection_selects_captured_button_without_executing_mapping(self):
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        controller, model = self._make_controller(selected_remote=True)
        callbacks = []
        listeners = []

        class FakeListener:
            def __init__(self, _button_callback, raw_callback):
                callbacks.append(raw_callback)
                self.started_with = None
                self.stop_calls = 0
                listeners.append(self)

            def start(self, device_path):
                self.started_with = device_path

            def stop(self):
                self.stop_calls += 1

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            return_value=["rc003-device-path"],
        ), mock.patch.object(
            qt_settings_app.raw_input_windows.hid_identity,
            "select_single_device_path",
            return_value="rc003-device-path",
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
            FakeListener,
        ):
            controller.startKeyDetection()

        self.assertTrue(controller.keyDetectionActive)
        controller._background_task_runner = None
        try:
            callbacks[0](
                qt_settings_app.raw_input_windows.RawInputEvent(
                    source="keyboard",
                    is_pressed=True,
                    button_id="power",
                    vkey=0xFF,
                    make_code=0x5E,
                    flags=0x0002,
                    message=0x0100,
                )
            )
            deadline = time.monotonic() + 1.0
            while (
                "已检测" not in controller.keyDetectionText
                and time.monotonic() < deadline
            ):
                app.processEvents()
                time.sleep(0.001)
            self.assertTrue(controller.keyDetectionActive)
            self.assertEqual(listeners[0].stop_calls, 0)
        finally:
            controller.shutdownBackgroundTasks()
        self.assertEqual(controller.selectedButtonId, "power")
        self.assertEqual(model.selected_button_id(), "power")
        self.assertIn("电源键", controller.keyDetectionText)
        self.assertIn("继续按按键可继续检测", controller.keyDetectionText)

    def test_real_key_detection_failure_is_reported_in_the_ui(self):
        controller, _ = self._make_controller(selected_remote=True)
        class UnavailableTap:
            status = frida_compat.HidTapState.UNAVAILABLE.value

            def __init__(self, _report_handler, *, status_handler, selected_key):
                self.status_handler = status_handler

            def start(self):
                return False

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            side_effect=RuntimeError("Raw Input unavailable"),
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
            UnavailableTap,
        ):
            controller.startKeyDetection()
        self.assertFalse(controller.keyDetectionActive)
        self.assertIn("Windows 按键通道启动失败", controller.keyDetectionText)
        self.assertIn("补充按键通道启动失败", controller.keyDetectionText)
        self.assertNotIn("Raw Input", controller.keyDetectionText)
        self.assertNotIn("HID tap", controller.keyDetectionText)

    def test_closed_supplemental_key_channel_explains_temporary_limit(self):
        controller, _ = self._make_controller()
        controller._key_detection_active = True
        controller._set_input_operation_state("key_detection", "active")

        controller._on_hid_tap_detection_status(
            frida_compat.HidTapState.UNHEALTHY.value,
            "gadget_connection_closed",
        )

        self.assertIn("补充按键通道暂不可用", controller.keyDetectionText)
        self.assertIn("返回键、音量键", controller.keyDetectionText)
        self.assertIn("正在重连", controller.keyDetectionText)
        self.assertNotIn("gadget_connection_closed", controller.keyDetectionText)
        self.assertNotIn("Raw Input", controller.keyDetectionText)
        self.assertNotIn("HID tap", controller.keyDetectionText)

    def test_local_detection_distinguishes_connecting_from_ready(self):
        controller, _ = self._make_controller(selected_remote=True)
        tap_instances = []

        class FakeListener:
            def __init__(self, _button_callback, _raw_callback):
                pass

            def start(self, _device_path):
                pass

            def stop(self):
                pass

        class ConnectingTap:
            def __init__(self, _report_handler, *, status_handler, selected_key):
                self.status_handler = status_handler
                tap_instances.append(self)

            def start(self):
                return True

            def stop(self):
                pass

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            return_value=["rc003-device-path"],
        ), mock.patch.object(
            qt_settings_app.raw_input_windows.hid_identity,
            "select_single_device_path",
            return_value="rc003-device-path",
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
            FakeListener,
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
            ConnectingTap,
        ):
            controller.startKeyDetection()

        self.assertTrue(controller.keyDetectionActive)
        self.assertIn("Windows 按键通道已启动", controller.keyDetectionText)
        self.assertIn("等待补充通道连接", controller.keyDetectionText)
        self.assertIn("约 1 分钟", controller.keyDetectionText)
        self.assertNotIn("均已就绪", controller.keyDetectionText)

        tap_instances[0].status_handler(
            frida_compat.HidTapState.ATTACHED_WAITING_IO.value,
            "",
        )

        self.assertIn("补充按键通道已连接", controller.keyDetectionText)
        self.assertIn("请按要检测的按键", controller.keyDetectionText)

        tap_instances[0].status_handler(frida_compat.HidTapState.READY.value, "")

        self.assertIn("两条按键通道均已就绪", controller.keyDetectionText)
        self.assertIn("13 个已知按键", controller.keyDetectionText)

    def test_tap_only_detection_tells_the_user_to_press_after_connection(self):
        controller, model = self._make_controller(selected_remote=True)
        tap_instances = []

        class ConnectingTap:
            def __init__(self, report_handler, *, status_handler, selected_key):
                self.report_handler = report_handler
                self.status_handler = status_handler
                tap_instances.append(self)

            def start(self):
                return True

            def stop(self):
                pass

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            side_effect=RuntimeError("Windows channel unavailable"),
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
            ConnectingTap,
        ):
            controller.startKeyDetection()

        self.assertTrue(controller.keyDetectionActive)
        self.assertIn("补充按键通道连接中", controller.keyDetectionText)
        self.assertIn("连接后请按要检测的按键", controller.keyDetectionText)

        tap_instances[0].status_handler(
            frida_compat.HidTapState.ATTACHED_WAITING_IO.value,
            "",
        )

        self.assertIn("请按要检测的按键", controller.keyDetectionText)

        tap_instances[0].report_handler(1, bytes.fromhex("520000000000"))

        self.assertTrue(controller.keyDetectionActive)
        self.assertEqual(controller.selectedButtonId, "up")
        self.assertEqual(model.selected_button_id(), "up")
        self.assertIn("继续按按键可继续检测", controller.keyDetectionText)

    def test_tap_detection_ignores_unknown_or_empty_reports(self):
        controller, _ = self._make_controller()
        controller._key_detection_active = True

        controller._on_key_detection_hid_report(1, bytes.fromhex("000000000000"))
        controller._on_key_detection_hid_report(1, bytes.fromhex("990000000000"))
        controller._on_key_detection_hid_report(1, bytes.fromhex("7f0000000000"))
        controller._on_key_detection_hid_report(2, bytes.fromhex("520000000000"))
        controller._on_key_detection_hid_report(1, bytes.fromhex("52000000"))

        self.assertTrue(controller.keyDetectionActive)
        self.assertEqual(controller.selectedButtonId, "ok")

    def test_local_detection_keeps_listening_until_the_user_stops(self):
        controller, _ = self._make_controller(selected_remote=True)
        listener = mock.Mock()
        tap = mock.Mock()
        listener_type = mock.Mock(return_value=listener)
        tap_type = mock.Mock(return_value=tap)
        tap.start.return_value = True

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            return_value=["rc003-device-path"],
        ), mock.patch.object(
            qt_settings_app.raw_input_windows.hid_identity,
            "select_single_device_path",
            return_value="rc003-device-path",
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
            listener_type,
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
            tap_type,
        ):
            controller.startKeyDetection()

        controller.pollKeyDetectionBridge()

        self.assertTrue(controller.keyDetectionActive)
        self.assertIs(controller._key_detection_listener, listener)
        self.assertIs(controller._key_detection_tap, tap)
        listener.stop.assert_not_called()
        tap.stop.assert_not_called()

    def test_real_key_detection_stops_when_bridge_status_is_unavailable(self):
        controller, _ = self._make_controller()

        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            side_effect=single_instance.SingleInstanceUnavailableError(
                "status unavailable"
            ),
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
        ) as enumerate_paths, mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
        ) as tap:
            controller.startKeyDetection()

        self.assertFalse(controller.keyDetectionActive)
        self.assertIn("无法确认后台服务状态", controller.keyDetectionText)
        enumerate_paths.assert_not_called()
        tap.assert_not_called()

    def test_real_key_detection_stops_when_bridge_status_cleanup_fails(self):
        controller, _ = self._make_controller()

        with mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            side_effect=single_instance.MutexCleanupError("close failed"),
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
        ) as enumerate_paths, mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
        ) as tap:
            controller.startKeyDetection()

        self.assertFalse(controller.keyDetectionActive)
        self.assertIn("无法确认后台服务状态", controller.keyDetectionText)
        enumerate_paths.assert_not_called()
        tap.assert_not_called()

    def test_failed_raw_listener_cleanup_retains_the_owner(self):
        controller, _ = self._make_controller(selected_remote=True)
        instances = []

        class StuckListener:
            def __init__(self, _button_callback, _raw_callback):
                instances.append(self)

            def start(self, _device_path):
                raise RuntimeError("start failed")

            def stop(self):
                raise RuntimeError("stop failed")

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            return_value=["rc003-device-path"],
        ), mock.patch.object(
            qt_settings_app.raw_input_windows.hid_identity,
            "select_single_device_path",
            return_value="rc003-device-path",
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
            StuckListener,
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
        ) as tap:
            controller.startKeyDetection()

        self.assertIs(controller._key_detection_listener, instances[0])
        self.assertTrue(controller.keyDetectionActive)
        tap.assert_not_called()

    def test_stop_key_detection_retains_each_owner_that_failed_to_stop(self):
        controller, _ = self._make_controller()
        listener = mock.Mock()
        tap = mock.Mock()
        listener.stop.side_effect = RuntimeError("listener stop failed")
        tap.stop.side_effect = RuntimeError("tap stop failed")
        controller._key_detection_listener = listener
        controller._key_detection_tap = tap
        controller._key_detection_active = True

        controller.stopKeyDetection()

        self.assertIs(controller._key_detection_listener, listener)
        self.assertIs(controller._key_detection_tap, tap)
        self.assertTrue(controller.keyDetectionActive)

    def test_detected_key_keeps_detection_running_for_the_next_press(self):
        controller, _ = self._make_controller()
        listener = mock.Mock()
        controller._key_detection_listener = listener
        controller._set_key_detection_active_state(True)
        controller._set_input_operation_state("key_detection", "active")

        controller._on_raw_key_detected("up", "")

        self.assertTrue(controller.keyDetectionActive)
        self.assertIs(controller._key_detection_listener, listener)
        self.assertIn("继续按按键可继续检测", controller.keyDetectionText)
        self.assertIn("停止检测", controller.keyDetectionText)

    def test_hotkey_start_failure_retains_a_still_running_capture(self):
        controller, _ = self._make_controller()
        capture = mock.Mock()
        capture.is_running = True
        capture.start.side_effect = RuntimeError("start failed")

        with mock.patch.object(
            qt_settings_app.hotkey_capture_windows,
            "HotkeyCapture",
            return_value=capture,
        ):
            self.assertTrue(controller.startHotkeyCapture())

        self.assertIs(controller._hotkey_capture, capture)

    def test_hotkey_start_returns_false_while_another_input_operation_is_active(self):
        controller, _ = self._make_controller()
        errors = []
        controller.hotkeyCaptureError.connect(errors.append)
        controller._set_input_operation_state("key_detection", "active")

        self.assertFalse(controller.startHotkeyCapture())

        self.assertEqual(controller._input_operation_kind, "key_detection")
        self.assertEqual(controller._input_operation_phase, "active")
        self.assertEqual(errors, ["另一项按键输入操作正在进行，请先结束。"])

    def test_mapping_hotkey_manual_text_is_normalized_without_voice_capture(self):
        controller, _ = self._make_controller()

        with mock.patch.object(controller, "_begin_input_operation_start") as begin:
            result = controller.normalizeMappingHotkeyText(
                "Lctrl+Win+左箭头"
            )

        self.assertEqual(
            result,
            {"ok": True, "text": "win+lctrl+left", "message": ""},
        )
        begin.assert_not_called()

    def test_mapping_hotkey_manual_text_returns_a_secure_key_error(self):
        controller, _ = self._make_controller()

        result = controller.normalizeMappingHotkeyText("Ctrl+Alt+Delete")

        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertIn("Windows 安全按键", result["message"])

    def test_voice_mode_cycle_text_is_detected_for_the_hotkey_lockout(self):
        controller, _ = self._make_controller()

        self.assertTrue(controller.isVoiceModeCycleText("语音模式切换"))
        self.assertTrue(controller.isVoiceModeCycleText("  语音模式切换 "))
        self.assertFalse(controller.isVoiceModeCycleText("语音一"))
        self.assertFalse(controller.isVoiceModeCycleText("复制"))
        self.assertFalse(controller.isVoiceModeCycleText(""))

    def test_hotkey_stop_failure_retains_capture_for_retry(self):
        controller, _ = self._make_controller()
        capture = mock.Mock()
        capture.stop.side_effect = RuntimeError("stop failed")
        controller._hotkey_capture = capture

        controller.stopHotkeyCapture()

        self.assertIs(controller._hotkey_capture, capture)

    def test_window_hide_waits_for_active_input_capture_to_stop(self):
        controller, _ = self._make_controller()
        capture = mock.Mock()
        controller._hotkey_capture = capture
        controller._set_input_operation_state("hotkey", "active")
        ready = []
        failed = []
        controller.windowHideReady.connect(lambda: ready.append(True))
        controller.windowHideFailed.connect(failed.append)

        controller.prepareForWindowHide()

        capture.stop.assert_called_once_with()
        self.assertIsNone(controller._hotkey_capture)
        self.assertEqual(controller._input_operation_phase, "idle")
        self.assertEqual(ready, [True])
        self.assertEqual(failed, [])

    def test_window_hide_failure_keeps_input_capture_for_retry(self):
        controller, _ = self._make_controller()
        capture = mock.Mock()
        capture.stop.side_effect = RuntimeError("stop failed")
        controller._hotkey_capture = capture
        controller._set_input_operation_state("hotkey", "active")
        ready = []
        failed = []
        controller.windowHideReady.connect(lambda: ready.append(True))
        controller.windowHideFailed.connect(failed.append)

        controller.prepareForWindowHide()

        capture.stop.assert_called_once_with()
        self.assertIs(controller._hotkey_capture, capture)
        self.assertEqual(controller._input_operation_phase, "active")
        self.assertEqual(ready, [])
        self.assertEqual(len(failed), 1)
        self.assertIn("停止", failed[0])

    def test_input_stop_worker_owns_the_resource_during_process_shutdown(self):
        controller, _ = self._make_controller()
        controller._background_task_runner = None
        entered = threading.Event()
        release = threading.Event()
        capture = mock.Mock()

        def stop_capture():
            entered.set()
            self.assertTrue(release.wait(timeout=2.0))

        capture.stop.side_effect = stop_capture
        controller._hotkey_capture = capture
        controller._set_input_operation_state("hotkey", "active")

        self.assertTrue(controller.stopHotkeyCapture())
        self.assertTrue(entered.wait(timeout=2.0))
        release.set()
        controller.shutdownForProcessExit()

        capture.stop.assert_called_once_with()
        self.assertIsNone(controller._hotkey_capture)

    def test_stop_worker_start_failure_restores_the_transferred_resource(self):
        controller, _ = self._make_controller()
        capture = mock.Mock()
        controller._hotkey_capture = capture
        controller._set_input_operation_state("hotkey", "active")

        def runner(_target, name):
            if name == "hotkey-stop":
                raise RuntimeError("worker unavailable")
            _target()

        controller._background_task_runner = runner

        self.assertFalse(controller.stopHotkeyCapture())
        self.assertIs(controller._hotkey_capture, capture)
        self.assertEqual(controller._input_operation_phase, "active")
        capture.stop.assert_not_called()

    def test_process_exit_still_releases_input_after_worker_shutdown_failure(self):
        controller, _ = self._make_controller()
        capture = mock.Mock()
        controller._hotkey_capture = capture
        controller._set_input_operation_state("hotkey", "active")
        controller.shutdownBackgroundTasks = mock.Mock(
            side_effect=RuntimeError("worker shutdown failed")
        )

        with self.assertRaises(RuntimeError):
            controller.shutdownForProcessExit()

        capture.stop.assert_called_once_with()
        self.assertIsNone(controller._hotkey_capture)

    def test_real_key_detection_accepts_missing_usage_from_hid_tap_and_keeps_both(self):
        controller, model = self._make_controller(selected_remote=True)
        raw_instances = []
        tap_instances = []

        class FakeListener:
            def __init__(self, _button_callback, _raw_callback):
                self.stop_calls = 0
                raw_instances.append(self)

            def start(self, _device_path):
                pass

            def stop(self):
                self.stop_calls += 1

        class FakeTap:
            def __init__(self, report_handler, *, status_handler, selected_key):
                self.report_handler = report_handler
                self.status_handler = status_handler
                self.status = frida_compat.HidTapState.STARTING.value
                self.stop_calls = 0
                tap_instances.append(self)

            def start(self):
                return True

            def stop(self):
                self.stop_calls += 1

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            return_value=["rc003-device-path"],
        ), mock.patch.object(
            qt_settings_app.raw_input_windows.hid_identity,
            "select_single_device_path",
            return_value="rc003-device-path",
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
            FakeListener,
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
            FakeTap,
        ):
            controller.startKeyDetection()
            tap_instances[0].report_handler(1, bytes.fromhex("f10000000000"))

        self.assertTrue(controller.keyDetectionActive)
        self.assertEqual(controller.selectedButtonId, "back")
        self.assertEqual(model.selected_button_id(), "back")
        self.assertIn("继续按按键可继续检测", controller.keyDetectionText)
        self.assertEqual(raw_instances[0].stop_calls, 0)
        self.assertEqual(tap_instances[0].stop_calls, 0)

    def test_running_bridge_detection_returns_button_without_starting_local_hid(self):
        controller, model = self._make_controller(selected_remote=True)
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        bridge_runtime_status.publish_status(
            controller._config_root,
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.UNAVAILABLE.value,
        )

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
        ) as raw_listener, mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
        ) as tap:
            controller.startKeyDetection()

        self.assertTrue(controller.keyDetectionActive)
        self.assertIsNotNone(controller._key_detection_bridge_request)
        self.assertEqual(
            controller.keyDetectionText,
            "请按下要检测的遥控器按键；检测时不执行映射",
        )
        raw_listener.assert_not_called()
        tap.assert_not_called()

        self.assertTrue(
            key_detection_bridge.publish_next_button(
                controller._config_root,
                "volume_down",
            )
        )
        first_token = controller._key_detection_bridge_request.token
        controller.pollKeyDetectionBridge()

        self.assertTrue(controller.keyDetectionActive)
        self.assertEqual(controller.selectedButtonId, "volume_down")
        self.assertEqual(model.selected_button_id(), "volume_down")
        self.assertIn("继续按按键可继续检测", controller.keyDetectionText)
        # 桥认领请求后会删掉请求文件，持续检测必须自动补一份。
        self.assertIsNotNone(controller._key_detection_bridge_request)
        self.assertNotEqual(
            controller._key_detection_bridge_request.token, first_token
        )

    def test_running_bridge_detection_keeps_the_request_armed_while_idle(self):
        controller, _ = self._make_controller(selected_remote=True)
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        bridge_runtime_status.publish_status(
            controller._config_root,
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.UNAVAILABLE.value,
        )
        controller.startKeyDetection()
        request = controller._key_detection_bridge_request
        controller._key_detection_bridge_requested_at -= (
            controller._KEY_DETECTION_REQUEST_REFRESH_SECONDS + 1.0
        )

        controller.pollKeyDetectionBridge()

        self.assertTrue(controller.keyDetectionActive)
        # 空闲超过刷新间隔：旧请求作废，重新补一份仍有效的请求。
        self.assertFalse(request.request_path.exists())
        self.assertIsNotNone(controller._key_detection_bridge_request)
        self.assertNotEqual(controller._key_detection_bridge_request.token, request.token)
        self.assertTrue(controller._key_detection_bridge_request.request_path.exists())

    def test_running_bridge_without_a_ready_input_channel_fails_immediately(self):
        controller, _ = self._make_controller()
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        bridge_runtime_status.publish_status(
            controller._config_root,
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE,
            pid=4321,
            raw_input_state="failed",
            hid_tap_state=frida_compat.HidTapState.UNAVAILABLE.value,
        )

        with mock.patch.object(
            qt_settings_app.key_detection_bridge,
            "request_detection",
        ) as request_detection:
            controller.startKeyDetection()

        request_detection.assert_not_called()
        self.assertFalse(controller.keyDetectionActive)
        self.assertIn("没有可用的按键通道", controller.keyDetectionText)

    def test_usage_guide_opens_the_project_website_and_reports_failure(self):
        controller, _ = self._make_controller()
        target = qt_settings_app.WEBSITE_GUIDE_URL
        for outcome in qt_settings_app.shell_targets.ExternalTargetOutcome:
            with self.subTest(outcome=outcome), mock.patch.object(
                qt_settings_app.shell_targets,
                "open_external_target",
                return_value=qt_settings_app.shell_targets.ExternalTargetResult(
                    outcome, target, "浏览器不可用"
                ),
            ) as opener:
                self.assertEqual(
                    controller.openUsageGuide(),
                    outcome is qt_settings_app.shell_targets.ExternalTargetOutcome.OPENED,
                )
                opener.assert_called_once_with(target)
                if outcome is qt_settings_app.shell_targets.ExternalTargetOutcome.OPEN_FAILED:
                    self.assertIn("浏览器不可用", controller.errorMessage)

    def test_about_links_open_author_and_website(self):
        controller, _ = self._make_controller()
        cases = (
            (controller.openWebsite, qt_settings_app.WEBSITE_URL),
            (controller.openAuthorPage, qt_settings_app.AUTHOR_URL),
        )
        opened = qt_settings_app.shell_targets.ExternalTargetOutcome.OPENED
        for slot, target in cases:
            with self.subTest(target=target), mock.patch.object(
                qt_settings_app.shell_targets,
                "open_external_target",
                return_value=qt_settings_app.shell_targets.ExternalTargetResult(opened, target),
            ) as opener:
                self.assertTrue(slot())
                opener.assert_called_once_with(target)

    def test_private_plugin_installation_is_manual_and_never_opens_official_zip(self):
        controller, _ = self._make_controller()
        with mock.patch.object(shell_targets, "open_external_target") as opener:
            self.assertFalse(controller.openVokiePluginDownload())
        opener.assert_not_called()
        self.assertIn("ButtonPoint2Vokie", controller.statusMessage)
        self.assertIn("手动安装", controller.statusMessage)
        self.assertIn("官方插件使用不同的配置目录", controller.statusMessage)

    def test_export_logs_reports_honestly_when_never_run(self):
        controller, _ = self._make_controller()
        destination = Path(self._tmpdir.name) / '日志.zip'
        controller.exportLogs(destination.as_uri())
        self.assertIn("暂无可导出", controller.statusMessage)
        self.assertFalse(destination.exists())
        self.assertFalse(controller.logExportBusy)

    def test_open_log_location_reports_outcomes_and_works_with_diagnostics_off(self):
        controller, _ = self._make_controller()
        controller._diagnostic_trace_enabled = False
        location = qt_settings_app.logging_setup.describe_log_location(controller._config_root)
        for outcome, message in (
            (qt_settings_app.logging_setup.LogOpenOutcome.OPENED, '已打开日志文件夹'),
            (qt_settings_app.logging_setup.LogOpenOutcome.DIRECTORY_MISSING, '日志文件夹尚未生成'),
            (qt_settings_app.logging_setup.LogOpenOutcome.OPEN_FAILED, '无法打开日志文件夹'),
        ):
            with self.subTest(outcome=outcome), mock.patch.object(
                qt_settings_app.logging_setup, 'open_log_location', return_value=
                    qt_settings_app.logging_setup.LogOpenResult(outcome, location, 'private error')) as opener:
                self.assertEqual(controller.openLogLocation(), outcome is qt_settings_app.logging_setup.LogOpenOutcome.OPENED)
                opener.assert_called_once_with(controller._config_root)
                self.assertIn(message, controller.statusMessage + controller.errorMessage)
                self.assertNotIn('private error', controller.statusMessage + controller.errorMessage)
        controller.shutdownBackgroundTasks()
        with mock.patch.object(qt_settings_app.logging_setup, 'open_log_location') as opener:
            self.assertFalse(controller.openLogLocation())
            opener.assert_not_called()

    def test_export_logs_with_diagnostics_off_and_repeated_clicks(self):
        import zipfile
        controller, _ = self._make_controller()
        controller._diagnostic_trace_enabled = False
        directory = controller._config_root / 'logs'
        directory.mkdir(parents=True)
        (directory / 'app.log').write_bytes(b'event\n')
        queued = []
        controller._background_task_runner = lambda target, name: queued.append(target)
        destination = Path(self._tmpdir.name) / '日志.zip'
        self.assertTrue(controller.exportLogs(destination.as_uri()))
        self.assertTrue(controller.logExportBusy)
        self.assertFalse(controller.exportLogs(destination.as_uri()))
        self.assertEqual(len(queued), 1)
        queued[0]()
        self.assertFalse(controller.logExportBusy)
        self.assertIn('已导出 1 个', controller.statusMessage)
        with zipfile.ZipFile(destination) as archive:
            self.assertEqual(archive.read('app.log'), b'event\n')

    def test_export_cancel_invalid_url_and_worker_start_failure(self):
        controller, _ = self._make_controller()
        with mock.patch.object(qt_settings_app.log_export, 'export_logs') as export:
            self.assertFalse(controller.exportLogs(''))
            self.assertFalse(controller.exportLogs('https://example.invalid/logs.zip'))
            export.assert_not_called()
        controller._background_task_runner = mock.Mock(side_effect=RuntimeError('private'))
        self.assertFalse(controller.exportLogs((Path(self._tmpdir.name) / '日志.zip').as_uri()))
        self.assertFalse(controller.logExportBusy)
        self.assertIn('导出失败', controller.errorMessage)
        self.assertNotIn('private', controller.errorMessage)

    def test_export_shutdown_cancels_queued_work_and_ignores_late_result(self):
        controller, _ = self._make_controller()
        queued = []
        controller._background_task_runner = lambda target, name: queued.append(target)
        destination = Path(self._tmpdir.name) / '日志.zip'
        controller.exportLogs(destination.as_uri())
        controller.shutdownBackgroundTasks()
        queued[0]()
        self.assertFalse(destination.exists())
        self.assertNotIn('已导出', controller.statusMessage)

    def test_private_controller_has_no_update_api_or_network_startup(self):
        from importlib.util import find_spec
        from motedeck import qt_settings_controller
        import socket
        import urllib.request

        self.assertIsNone(find_spec("motedeck.application_update"))
        self.assertFalse(hasattr(qt_settings_controller, "APPLICATION_UPDATE_CHECK_ENABLED"))
        with (
            mock.patch.object(socket, "create_connection") as connect,
            mock.patch.object(urllib.request, "urlopen") as download,
            mock.patch.object(shell_targets, "open_external_target") as opener,
            mock.patch.object(audio_output, "enumerate_output_endpoints", return_value=[]),
        ):
            controller, _ = self._make_controller()
            for name in dir(controller):
                normalized = name.casefold().lstrip("_")
                self.assertFalse(
                    "applicationupdate" in normalized.replace("_", "")
                    or "rescue" in normalized,
                    name,
                )
            controller._set_error_message("原有设备错误", controller._DEVICE_PAGE_INDEX)
            self.assertTrue(controller.shutdownBackgroundTasks())
            self.assertEqual(controller.errorMessage, "原有设备错误")
        connect.assert_not_called()
        download.assert_not_called()
        opener.assert_not_called()

    def test_private_settings_and_shutdown_leave_official_recovery_files_untouched(self):
        from motedeck import private_profile

        root = Path(self._tmpdir.name)
        sentinels = {
            root / official / rel: b"official-sentinel"
            for official in ("MoteDeck", "RemoteMic/RC003")
            for rel in ("config.json", "updates/old-package.zip", "rescue/installer.exe")
        }
        for path, data in sentinels.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        private = root / "ClickPilot"
        private_package = private / "updates" / "old-package.zip"
        private_package.parent.mkdir(parents=True)
        private_package.write_bytes(b"private-sentinel")
        with (
            mock.patch.object(private_profile, "_active", True),
            mock.patch.object(audio_output, "enumerate_output_endpoints", return_value=[]),
        ):
            controller, _ = self._make_controller()
            self.assertEqual(controller._config_root, private)
            self.assertTrue(controller._persist_desktop_behavior("minimize_to_tray", False))
            self.assertTrue(controller.shutdownBackgroundTasks())
        self.assertTrue((private / "config.json").is_file())
        self.assertEqual(private_package.read_bytes(), b"private-sentinel")
        for path, data in sentinels.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        official_files = {
            path for product in ("MoteDeck", "RemoteMic")
            for path in (root / product).rglob("*") if path.is_file()
        }
        self.assertEqual(official_files, set(sentinels))

    def test_open_bluetooth_settings_reports_the_uri_it_opened(self):
        controller, _ = self._make_controller()
        controller._set_error_message("stale error")
        fake_result = shell_targets.ExternalTargetResult(
            outcome=shell_targets.ExternalTargetOutcome.OPENED,
            target=shell_targets.BLUETOOTH_SETTINGS_URI,
        )
        with mock.patch.object(
            shell_targets, "open_external_target", return_value=fake_result
        ) as fake_open:
            controller.openBluetoothSettings()
        fake_open.assert_called_once_with(shell_targets.BLUETOOTH_SETTINGS_URI)
        self.assertIn(shell_targets.BLUETOOTH_SETTINGS_URI, controller.statusMessage)
        self.assertEqual(controller.errorMessage, "")

    def test_open_microphone_privacy_settings_uses_the_windows_privacy_uri(self):
        controller, _ = self._make_controller()
        fake_result = shell_targets.ExternalTargetResult(
            outcome=shell_targets.ExternalTargetOutcome.OPENED,
            target=shell_targets.MICROPHONE_PRIVACY_SETTINGS_URI,
        )
        with mock.patch.object(
            shell_targets, "open_external_target", return_value=fake_result
        ) as fake_open:
            controller.openMicrophonePrivacySettings()
        fake_open.assert_called_once_with(
            shell_targets.MICROPHONE_PRIVACY_SETTINGS_URI
        )

    def test_open_sound_settings_uses_the_windows_sound_uri(self):
        controller, _ = self._make_controller()
        fake_result = shell_targets.ExternalTargetResult(
            outcome=shell_targets.ExternalTargetOutcome.OPENED,
            target=shell_targets.SOUND_SETTINGS_URI,
        )
        with mock.patch.object(
            shell_targets, "open_external_target", return_value=fake_result
        ) as fake_open:
            controller.openSoundSettings()
        fake_open.assert_called_once_with(shell_targets.SOUND_SETTINGS_URI)

    def test_open_speech_settings_reports_a_failure_honestly(self):
        controller, _ = self._make_controller()
        fake_result = shell_targets.ExternalTargetResult(
            outcome=shell_targets.ExternalTargetOutcome.OPEN_FAILED,
            target=shell_targets.SPEECH_SETTINGS_URI,
            error="no handler registered",
        )
        with mock.patch.object(
            shell_targets, "open_external_target", return_value=fake_result
        ):
            controller.openSpeechSettings()
        self.assertEqual(controller.statusMessage, "")
        self.assertIn("no handler registered", controller.errorMessage)

    def test_select_and_persist_output_endpoint_succeeds_and_updates_options(self):
        controller, _ = self._make_controller()
        persisted = []
        controller.outputEndpointPersisted.connect(lambda: persisted.append(True))
        with mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ) as preflight:
            result = controller.selectAndPersistOutputEndpoint(
                "CABLE Input", "Windows WASAPI"
            )
        self.assertTrue(result)
        preflight.assert_called_once_with(
            "CABLE Input",
            "Windows WASAPI",
            cancel_event=mock.ANY,
        )
        cancel_event = preflight.call_args.kwargs["cancel_event"]
        self.assertFalse(cancel_event.is_set())
        controller._application_exit_intent.set()
        self.assertTrue(cancel_event.is_set())
        controller._application_exit_intent.clear()
        reloaded = config.load_config(config.config_path(controller._config_root))
        self.assertEqual(reloaded["output_endpoint_name"], "CABLE Input")
        self.assertEqual(reloaded["output_endpoint_host_api"], "Windows WASAPI")
        self.assertEqual(persisted, [True])

    def test_output_endpoint_change_rejects_bridge_and_driver_actions(self):
        blockers = (
            (
                "bridge_launch",
                lambda controller: controller._set_bridge_launch_phase("starting"),
                lambda controller: controller._set_bridge_launch_phase("idle"),
            ),
            (
                "driver_action",
                lambda controller: qt_settings_app._driver_action_active_event.set(),
                lambda controller: qt_settings_app._driver_action_active_event.clear(),
            ),
        )

        for name, start, stop in blockers:
            with self.subTest(name=name):
                controller, _ = self._make_controller()
                start(controller)
                try:
                    with mock.patch.object(
                        qt_settings_app.windows_diagnostics,
                        "preflight_output_endpoint_isolated",
                    ) as preflight:
                        result = controller.selectAndPersistOutputEndpoint(
                            "CABLE Input", "Windows WASAPI"
                        )
                finally:
                    stop(controller)

                self.assertFalse(result)
                preflight.assert_not_called()

    def test_select_and_persist_output_endpoint_returns_false_on_persistence_failure(self):
        # XRBM-031 RETRY 1 item 3: a config-save failure (disk full,
        # permission denied, ...) must never raise out of this Slot and
        # must never be reported as a successful save.
        controller, _ = self._make_controller()
        original_config = dict(controller._config)
        with mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ), mock.patch.object(config, "save_config", side_effect=OSError("disk full")):
            result = controller.selectAndPersistOutputEndpoint("CABLE Input", "Windows WASAPI")
        self.assertFalse(result)
        # The in-memory config must not look saved when it was not.
        self.assertEqual(controller._config, original_config)

    def test_select_and_persist_output_endpoint_never_raises_on_unexpected_error(self):
        controller, _ = self._make_controller()
        with mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ), mock.patch.object(config, "save_config", side_effect=RuntimeError("boom")):
            result = controller.selectAndPersistOutputEndpoint("CABLE Input", "")
        self.assertFalse(result)

    def test_select_and_persist_output_endpoint_rejects_failed_preflight(self):
        controller, _ = self._make_controller()
        original_config = dict(controller._config)
        with mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
            side_effect=audio_output.AudioOutputUnavailableError("cannot open"),
        ), mock.patch.object(config, "save_config") as save_config:
            result = controller.selectAndPersistOutputEndpoint(
                "CABLE Input", "Windows WASAPI"
            )
        self.assertFalse(result)
        save_config.assert_not_called()
        self.assertEqual(controller._config, original_config)

    def test_output_endpoint_preflight_cancelled_by_exit_reports_exit_reason(self):
        model = self.Model()
        background_tasks = []
        completions = []

        def runner(target, name):
            if name == "audio-endpoint-preflight":
                background_tasks.append((target, name))
            else:
                target()

        controller = self._new_controller(
            model,
            background_task_runner=runner,
        )
        original_config = dict(controller._config)

        with mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
            side_effect=audio_output.AudioOutputUnavailableError("cancelled"),
        ), mock.patch.object(config, "save_config") as save_config:
            self.assertTrue(
                controller._select_and_persist_output_endpoint(
                    "CABLE Input",
                    "Windows WASAPI",
                    lambda ok, message: completions.append((ok, message)),
                )
            )
            self.assertEqual(len(background_tasks), 1)

            controller.requestApplicationExit()
            background_tasks.pop()[0]()

        self.assertEqual(
            completions,
            [(False, "程序正在退出，未保存输出端点。")],
        )
        save_config.assert_not_called()
        self.assertEqual(controller._config, original_config)

    # -- saved profiles carry the voice mode ------------------------------

    def test_voice_profiles_rows_carry_the_automatic_mode_tag(self):
        controller, _ = self._make_controller()
        self.assertTrue(controller._persist_voice_config_fields({
            "voice_input_source": config.VOICE_INPUT_SOURCE_LOCAL,
            "voice_local_input_device": "USB 麦克风",
        }))

        saved = controller.mappingPresetAction("save", "", "会议")
        self.assertTrue(saved["ok"], saved)
        row = next(item for item in controller.voiceProfiles
                   if item["id"] == saved["id"])
        self.assertEqual(row["name"], "会议")
        self.assertEqual(row["mode_tag"], "模式2 · USB 麦克风")
        self.assertEqual(row["label"], "会议（模式2 · USB 麦克风）")
        self.assertEqual(row["voice_input_source"],
                         config.VOICE_INPUT_SOURCE_LOCAL)
        self.assertEqual(row["voice_local_input_device"], "USB 麦克风")
        self.assertEqual(row["voice_conflicts"], [])
        self.assertEqual(row["voice_conflict_text"], "")

        # 模式1 never stores a device name: it always means the remote itself.
        self.assertTrue(controller._persist_voice_config_fields({
            "voice_input_source": config.VOICE_INPUT_SOURCE_REMOTE,
            "voice_local_input_device": "USB 麦克风",
        }))
        remote = controller.mappingPresetAction("save", "", "遥控器")
        self.assertTrue(remote["ok"], remote)
        remote_row = next(item for item in controller.voiceProfiles
                          if item["id"] == remote["id"])
        self.assertEqual(remote_row["label"], "遥控器（模式1）")
        self.assertEqual(remote_row["voice_local_input_device"], "")

    def test_mode_1_profile_flags_and_refuses_voice_keys_it_cannot_fire(self):
        controller, _ = self._make_controller()
        self.assertTrue(controller._persist_voice_config_fields({
            "voice_input_source": config.VOICE_INPUT_SOURCE_REMOTE,
            "voice_local_input_device": "",
        }))
        bindings = copy.deepcopy(controller._bindings)
        bindings["bindings"]["ok"] = {"kind": "voice_hold_2", "keys": []}
        identity = app_profiles.AppProfileStore(controller._config_root).create(
            "旧布局", app_profiles.snapshot(bindings, controller._selected_device_id()),
            voice_input_source=config.VOICE_INPUT_SOURCE_REMOTE)
        controller._refresh_mapping_presets()
        before_ok = copy.deepcopy(controller._bindings["bindings"]["ok"])

        row = next(item for item in controller.voiceProfiles
                   if item["id"] == identity)
        self.assertEqual(len(row["voice_conflicts"]), 1)
        self.assertIn("模式1 只能用遥控器的话筒键", row["voice_conflict_text"])

        result = controller.mappingPresetAction("apply", identity, "")
        self.assertFalse(result["ok"])
        self.assertIn("请先把这些按键上的语音操作改掉", result["message"])
        self.assertIn(row["voice_conflicts"][0], result["message"])
        # A rejected apply must leave the live layout untouched.
        self.assertEqual(controller._bindings["bindings"]["ok"], before_ok)

    def test_applying_a_profile_restores_its_voice_mode_and_microphone(self):
        controller, _ = self._make_controller()
        self.assertTrue(controller._persist_voice_config_fields({
            "voice_input_source": config.VOICE_INPUT_SOURCE_LOCAL,
            "voice_local_input_device": "USB 麦克风",
        }))
        saved = controller.mappingPresetAction("save", "", "会议")
        self.assertTrue(saved["ok"], saved)
        self.assertTrue(controller._persist_voice_config_fields({
            "voice_input_source": config.VOICE_INPUT_SOURCE_REMOTE,
            "voice_local_input_device": "",
        }))

        applied = controller.mappingPresetAction("apply", saved["id"], "")
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(config.voice_input_source(controller._config),
                         config.VOICE_INPUT_SOURCE_LOCAL)
        self.assertEqual(config.voice_local_input_device(controller._config),
                         "USB 麦克风")
        self.assertIn("语音模式已切换", applied["message"])
        self.assertTrue(next(row for row in controller.voiceProfiles
                             if row["id"] == saved["id"])["applied"])

    def test_voice_short_press_resend_toggle_persists_and_notifies(self):
        controller, _ = self._make_controller()

        def resend_enabled():
            row = next(
                row for row in controller.voiceKeyConfigs if row["id"] == 1
            )
            return bool(row["shortPressResend"])

        changed = []
        controller.voiceKeyConfigsChanged.connect(
            lambda: changed.append(resend_enabled())
        )
        self.assertFalse(resend_enabled(), "默认必须关闭")

        controller.setVoiceKeyConfigShortPressResend(1, True)

        self.assertTrue(resend_enabled())
        self.assertEqual(changed, [True])
        persisted = config.load_config(config.config_path(controller._config_root))
        self.assertTrue(persisted["voice_key_configs"][0]["short_press_resend"])

    def test_export_all_mapping_presets_writes_a_library_backup(self):
        controller, _ = self._make_controller()
        first = controller.mappingPresetAction("save", "", "工作")
        self.assertTrue(first["ok"], first)
        second = controller.mappingPresetAction("copy", first["id"], "工作 副本")
        self.assertTrue(second["ok"], second)

        export = Path(self._tmpdir.name) / "library.json"
        result = controller.exportAllMappingPresets(export.as_uri())
        self.assertTrue(result["ok"], result)
        document = json.loads(export.read_text(encoding="utf-8"))
        self.assertEqual(document["format"], app_profiles.LIBRARY_FORMAT)
        self.assertEqual(document["schema_version"],
                         app_profiles.LIBRARY_SCHEMA_VERSION)
        self.assertEqual({entry["id"] for entry in document["profiles"]},
                         {first["id"], second["id"]})
        self.assertEqual(document["global"]["mapping"]["bindings"]["ok"],
                         app_profiles.snapshot(controller._bindings)["bindings"]["ok"])
        self.assertNotIn("physical_bindings", document["global"]["mapping"])

        rejected = controller.exportAllMappingPresets("https://example.com/library.json")
        self.assertFalse(rejected["ok"])
        self.assertIn("本地", rejected["message"])

    def _assert_playback_unmute_did_not_drop_neighbors(self, saved):
        self.assertEqual(
            saved["output_endpoint_name"], "CABLE Input (VB-Audio Virtual Cable)"
        )
        self.assertEqual(saved["output_endpoint_host_api"], "Windows WASAPI")
        self.assertEqual(saved["voice_hotkey"], "ctrl+l")
        self.assertEqual(saved["voice_hotkeys"], {"hold": "ctrl+l"})
        self.assertEqual(
            {entry["id"]: entry["hotkey"] for entry in saved["voice_key_configs"]},
            {1: "ctrl+l", 2: "ctrl+k"},
        )
        self.assertEqual(
            {entry["id"]: entry["name"] for entry in saved["voice_key_configs"]},
            {1: "微信", 2: "备用"},
        )
        self.assertNotIn("voice_other_key_switch", saved)
        self.assertIs(saved["voice_cycle_short_press"], False)
        self.assertIs(saved["ime_capture_switch"], False)
        raw = json.loads(
            config.config_path(config.config_root()).read_text(encoding="utf-8")
        )
        self.assertIs(raw["playback_unmute_on_voice"], saved["playback_unmute_on_voice"])
        self.assertNotIn("remote_settings", raw)
        self.assertEqual(raw["output_endpoint_name"], saved["output_endpoint_name"])

    def test_continuous_detection_keeps_owner_when_explicit_stop_cannot_start(self):
        controller, _ = self._make_controller()
        listener = mock.Mock()
        controller._key_detection_listener = listener
        controller._set_key_detection_active_state(True)
        controller._set_input_operation_state("key_detection", "active")

        with mock.patch.object(
            controller,
            "_start_background_task",
            side_effect=RuntimeError("simulated stop start failure"),
        ):
            controller._on_raw_key_detected("up", "")
            self.assertEqual(controller.selectedButtonId, "up")
            self.assertTrue(controller.keyDetectionActive)
            self.assertFalse(controller.stopKeyDetection())

        self.assertTrue(controller.keyDetectionActive)
        self.assertIs(controller._key_detection_listener, listener)
        self.assertIn("无法启动按键输入停止任务", controller.keyDetectionText)
        listener.stop.assert_not_called()

        self.assertTrue(controller.stopKeyDetection())
        listener.stop.assert_called_once_with()
        self.assertFalse(controller.keyDetectionActive)
        self.assertIsNone(controller._key_detection_listener)

    def test_continuous_detection_surfaces_cleanup_failure_and_retries_owned_listener(self):
        controller, _ = self._make_controller()
        listener = mock.Mock()
        listener.stop.side_effect = RuntimeError("listener stop failed")
        controller._key_detection_listener = listener
        controller._set_key_detection_active_state(True)
        controller._set_input_operation_state("key_detection", "active")

        self.assertTrue(controller.stopKeyDetection())  # request admitted, not settled
        self.assertTrue(controller.keyDetectionActive)
        self.assertIs(controller._key_detection_listener, listener)
        self.assertIn("停止 Windows 按键通道时出错", controller.keyDetectionText)
        self.assertIn("listener stop failed", controller.keyDetectionText)
        self.assertNotIn("等待真实按键超时", controller.keyDetectionText)

        self.assertFalse(controller.shutdownForProcessExit())
        self.assertEqual(controller._input_operation_phase, "cleanup_pending")
        self.assertIs(controller._key_detection_listener, listener)
        listener.stop.side_effect = None
        self.assertTrue(controller.shutdownForProcessExit())
        self.assertFalse(controller.keyDetectionActive)
        self.assertIsNone(controller._key_detection_listener)
        self.assertEqual(listener.stop.call_count, 3)

    def test_continuous_local_detection_survives_timeout_and_explicit_stop_closes_both(self):
        controller, _ = self._make_controller(selected_remote=True)
        listener = mock.Mock()
        tap = mock.Mock()
        listener_type = mock.Mock(return_value=listener)
        tap_type = mock.Mock(return_value=tap)
        tap.start.return_value = True

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            return_value=["rc003-device-path"],
        ), mock.patch.object(
            qt_settings_app.raw_input_windows.hid_identity,
            "select_single_device_path",
            return_value="rc003-device-path",
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
            listener_type,
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
            tap_type,
        ):
            controller.startKeyDetection()

        future = time.monotonic() + 2 * controller._KEY_DETECTION_TIMEOUT_SECONDS
        with mock.patch.object(time, "monotonic", return_value=future):
            controller.pollKeyDetectionBridge()
            controller._on_raw_key_detected("left", "")

        self.assertTrue(controller.keyDetectionActive)
        self.assertEqual(controller.selectedButtonId, "left")
        self.assertIs(controller._key_detection_listener, listener)
        self.assertIs(controller._key_detection_tap, tap)
        listener.stop.assert_not_called()
        tap.stop.assert_not_called()

        self.assertTrue(controller.stopKeyDetection())
        self.assertFalse(controller.keyDetectionActive)
        self.assertIsNone(controller._key_detection_listener)
        self.assertIsNone(controller._key_detection_tap)
        listener.stop.assert_called_once_with()
        tap.stop.assert_called_once_with()

    def test_playback_unmute_save_keeps_hotkeys_endpoints_and_other_keys(self):
        path = config.config_path(config.config_root())
        stored = config.default_config()
        stored["output_endpoint_name"] = "CABLE Input (VB-Audio Virtual Cable)"
        stored["output_endpoint_host_api"] = "Windows WASAPI"
        stored["voice_hotkey"] = "ctrl+l"
        stored["voice_other_key_switch"] = True
        stored["voice_cycle_short_press"] = False
        stored["ime_capture_switch"] = False
        stored = config.update_voice_key_config(stored, 1, hotkey="ctrl+l", name="微信")
        stored = config.add_voice_key_config(stored)
        stored = config.update_voice_key_config(stored, 2, hotkey="ctrl+k", name="备用")
        config.save_config(path, stored)

        controller, _model = self._make_controller()
        self.assertTrue(controller.playbackUnmuteOnVoice)
        self.assertFalse(controller.voiceCycleShortPress)

        self.assertTrue(controller.addPlaybackUnmuteProcess("  My Player.EXE  ")["ok"])
        self.assertEqual(controller.playbackUnmuteCustomProcesses, ["my player.exe"])
        self.assertFalse(controller.addPlaybackUnmuteProcess("my player.exe")["ok"])
        self.assertFalse(controller.addPlaybackUnmuteProcess("chrome.exe")["ok"])
        self.assertFalse(controller.addPlaybackUnmuteProcess("msedgewebview2.exe")["ok"])
        self.assertFalse(controller.addPlaybackUnmuteProcess("*.exe")["ok"])
        self.assertFalse(controller.removePlaybackUnmuteProcess("chrome.exe")["ok"])

        controller.setPlaybackUnmuteOnVoice(True)
        self.assertTrue(controller.playbackUnmuteOnVoice)
        saved = config.load_config(path)
        self.assertIs(saved["playback_unmute_on_voice"], True)
        self._assert_playback_unmute_did_not_drop_neighbors(saved)

        controller.setPlaybackUnmuteOnVoice(False)
        self.assertFalse(controller.playbackUnmuteOnVoice)
        saved = config.load_config(path)
        self.assertIs(saved["playback_unmute_on_voice"], False)
        self.assertEqual(config.playback_unmute_custom_processes(saved), ["my player.exe"])
        self.assertTrue(controller.removePlaybackUnmuteProcess("MY PLAYER.EXE")["ok"])
        self.assertEqual(config.playback_unmute_custom_processes(config.load_config(path)), [])
        self._assert_playback_unmute_did_not_drop_neighbors(saved)
        self.assertFalse(controller.voiceCycleShortPress)

    def test_playback_unmute_opt_out_saves_with_existing_mic_tap_conflict(self):
        root = config.config_root()
        stored = config.default_config()
        stored["voice_cycle_short_press"] = True
        stored["button_double_click_interval_ms"] = {"mic": 0}
        bindings = config.default_key_bindings()
        bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ESCAPE
        ).to_dict()
        config.save_config(config.config_path(root), stored)
        config.save_key_bindings(config.key_bindings_path(root), bindings)

        controller, _model = self._make_controller()
        self.assertTrue(config.voice_tap_validation_message(controller._config, controller._bindings))
        self.assertTrue(controller.playbackUnmuteOnVoice)

        controller.setPlaybackUnmuteOnVoice(False)

        reopened, _model = self._make_controller()
        self.assertFalse(controller.playbackUnmuteOnVoice)
        self.assertFalse(reopened.playbackUnmuteOnVoice)
        self.assertTrue(reopened.voiceCycleShortPress)

    def test_continuous_detection_selects_missing_hid_usage_and_process_exit_closes_both(self):
        controller, model = self._make_controller(selected_remote=True)
        raw_instances = []
        tap_instances = []

        class FakeListener:
            def __init__(self, _button_callback, _raw_callback):
                self.stop_calls = 0
                raw_instances.append(self)

            def start(self, _device_path):
                pass

            def stop(self):
                self.stop_calls += 1

        class FakeTap:
            def __init__(self, report_handler, *, status_handler, selected_key):
                self.report_handler = report_handler
                self.status_handler = status_handler
                self.status = frida_compat.HidTapState.STARTING.value
                self.stop_calls = 0
                tap_instances.append(self)

            def start(self):
                return True

            def stop(self):
                self.stop_calls += 1

        with mock.patch.object(
            qt_settings_app.raw_input_windows,
            "enumerate_matching_device_paths",
            return_value=["rc003-device-path"],
        ), mock.patch.object(
            qt_settings_app.raw_input_windows.hid_identity,
            "select_single_device_path",
            return_value="rc003-device-path",
        ), mock.patch.object(
            qt_settings_app.raw_input_windows,
            "RawInputButtonListener",
            FakeListener,
        ), mock.patch.object(
            qt_settings_app.frida_compat,
            "RC003HidReportTap",
            FakeTap,
        ):
            controller.startKeyDetection()
            tap_instances[0].report_handler(1, bytes.fromhex("f10000000000"))

        self.assertTrue(controller.keyDetectionActive)
        self.assertEqual(controller.selectedButtonId, "back")
        self.assertEqual(model.selected_button_id(), "back")
        self.assertIn("继续按按键可继续检测", controller.keyDetectionText)
        self.assertEqual(raw_instances[0].stop_calls, 0)
        self.assertEqual(tap_instances[0].stop_calls, 0)

        self.assertTrue(controller.shutdownForProcessExit())
        self.assertFalse(controller.keyDetectionActive)
        self.assertIsNone(controller._key_detection_listener)
        self.assertIsNone(controller._key_detection_tap)
        self.assertEqual(raw_instances[0].stop_calls, 1)
        self.assertEqual(tap_instances[0].stop_calls, 1)
        # A late HID report no longer owns the selection after shutdown.
        controller.selectButton("power")
        tap_instances[0].report_handler(1, bytes.fromhex("f10000000000"))
        self.assertEqual(model.selected_button_id(), "power")

    def test_continuous_bridge_detection_renews_and_explicit_stop_cancels(self):
        controller, _ = self._make_controller(selected_remote=True)
        self._bridge_status_patch.stop()
        self._bridge_status_patch = mock.patch.object(
            qt_settings_app.single_instance,
            "bridge_instance_running",
            return_value=True,
        )
        self._bridge_status_patch.start()
        bridge_runtime_status.publish_status(
            controller._config_root,
            bridge_runtime_status.BridgeConnectionState.CONNECTED,
            pid=4321,
            raw_input_state="ready",
            hid_tap_state=frida_compat.HidTapState.UNAVAILABLE.value,
        )
        controller.startKeyDetection()
        request = controller._key_detection_bridge_request
        future = time.monotonic() + 2 * controller._KEY_DETECTION_TIMEOUT_SECONDS
        with mock.patch.object(time, "monotonic", return_value=future):
            controller.pollKeyDetectionBridge()

        renewed = controller._key_detection_bridge_request
        self.assertTrue(controller.keyDetectionActive)
        self.assertNotEqual(renewed.token, request.token)
        self.assertFalse(request.request_path.exists())
        self.assertTrue(renewed.request_path.exists())

        self.assertTrue(key_detection_bridge.publish_next_button(controller._config_root, "left"))
        controller.pollKeyDetectionBridge()
        self.assertEqual(controller.selectedButtonId, "left")
        self.assertTrue(controller.keyDetectionActive)
        last_request = controller._key_detection_bridge_request
        self.assertTrue(last_request.request_path.exists())

        self.assertTrue(controller.stopKeyDetection())
        self.assertFalse(controller.keyDetectionActive)
        self.assertIsNone(controller._key_detection_bridge_request)
        self.assertFalse(last_request.request_path.exists())
        self.assertFalse(key_detection_bridge.has_pending_request(controller._config_root))
        controller.pollKeyDetectionBridge()
        self.assertFalse(key_detection_bridge.has_pending_request(controller._config_root))

    def test_voice_mapping_ready_reads_saved_mic_primary_and_hold(self):
        controller, _ = self._make_controller()

        self.assertTrue(controller.voiceMappingReady)

        # Default tap+hold is ready; an ordinary primary does not disable PTT.
        controller._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ESCAPE
        ).to_dict()
        controller.voiceMappingReadyChanged.emit()

        self.assertTrue(controller.voiceMappingReady)
        controller._bindings["secondary_bindings"]["mic"] = {}
        self.assertFalse(controller.voiceMappingReady)

        controller._bindings["bindings"]["mic"] = {"kind": "broken"}
        controller.voiceMappingReadyChanged.emit()

        self.assertFalse(controller.voiceMappingReady)

@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)

class DiagnosticsControllerTests(unittest.TestCase):
    """DiagnosticsController (XRBM-031) runs every check on a background
    thread and delivers results via a cross-thread Qt signal - unlike
    SettingsControllerTests above, these tests need a real (offscreen)
    QGuiApplication instance so ``processEvents()`` can actually pump the
    queued cross-thread delivery; constructing one here never touches
    QQuickStyle/QML, so it does not conflict with the separate
    once-per-process QQuickStyle constraint the QML-engine subprocess tests
    below work around.
    """

    def setUp(self):
        classes = qt_settings_app._load_qt_classes()
        self.Model = classes["ButtonMappingModel"]
        self.SettingsController = classes["SettingsController"]
        self._diagnostics_controllers = []
        self._settings_controllers = []
        diagnostics_type = classes["DiagnosticsController"]
        def create_diagnostics(*args, **kwargs):
            controller = diagnostics_type(*args, **kwargs)
            self._diagnostics_controllers.append(controller)
            return controller
        self.DiagnosticsController = create_diagnostics
        QGuiApplication = classes["QGuiApplication"]
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self._tmpdir = tempfile.TemporaryDirectory()
        self._env_patch = mock.patch.dict(os.environ, {"LOCALAPPDATA": self._tmpdir.name})
        self._env_patch.start()
        # Matches config_root() with the SAME LOCALAPPDATA-derived path
        # SettingsController itself computes internally (config.config_root()),
        # NOT the bare tmpdir - otherwise DiagnosticsController would read/
        # write a different directory than the one SettingsController's own
        # config actually lives in.
        self._config_root = config.config_root()
        # Defensive (XRBM-031 RETRY 2): this is process-global, persistent
        # state - never start a test with it left set by a previous
        # test/failure, and never leave it set for the next one.
        qt_settings_app._diagnostics_shutdown_event.clear()
        qt_settings_app._vb_cable_test_active_event.clear()
        qt_settings_app._driver_action_active_event.clear()

    def tearDown(self):
        # Keep every QObject alive until its real diagnostic worker has stopped.
        # Letting a method-local controller die before a queued worker emit can
        # corrupt the Windows Qt heap and fail an unrelated following test.
        qt_settings_app._shutdown_diagnostics_workers()
        with qt_settings_app._diagnostics_threads_lock:
            pending = [thread for thread in qt_settings_app._diagnostics_threads
                       if thread.is_alive()]
        self.assertEqual(pending, [], "diagnostics fixture leaked a live worker")
        for controller in self._settings_controllers:
            controller._mapping_auto_save_timer.stop()
            self.SettingsController.shutdownBackgroundTasks(controller)
        self.app.processEvents()
        self._diagnostics_controllers.clear()
        self._settings_controllers.clear()
        qt_settings_app._diagnostics_shutdown_event.clear()
        qt_settings_app._vb_cable_test_active_event.clear()
        qt_settings_app._driver_action_active_event.clear()
        self._env_patch.stop()
        self._tmpdir.cleanup()

    def _make_settings_controller(self):
        model = self.Model()
        controller = self.SettingsController(
            model,
            background_task_runner=lambda target, _name: target(),
        )
        self._settings_controllers.append(controller)
        return controller

    def _pump_until(self, predicate, timeout_seconds=5.0):
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_initial_construction_starts_a_refresh_that_completes(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self.assertTrue(diag.isRefreshing)
        self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))
        self.assertEqual(len(diag.checkResults), 5)
        ids = {row["checkId"] for row in diag.checkResults}
        self.assertNotIn("dictation", ids)
        self.assertTrue(all("resultCode" in row for row in diag.checkResults))

    def test_persisted_endpoint_rechecks_and_discards_an_inflight_stale_result(self):
        old_refresh_started = threading.Event()
        release_old_refresh = threading.Event()
        calls = []
        failed_report = windows_diagnostics.DiagnosticsReport(
            checks=(
                windows_diagnostics.CheckResult(
                    "output_endpoint",
                    "输出端点",
                    windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
                    windows_diagnostics.CheckStatus.FAIL,
                    "未选择输出端点",
                    "failed",
                ),
            )
        )
        passed_report = windows_diagnostics.DiagnosticsReport(
            checks=(
                windows_diagnostics.CheckResult(
                    "output_endpoint",
                    "输出端点",
                    windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
                    windows_diagnostics.CheckStatus.PASS,
                    "已选择 CABLE Input",
                    "ready",
                ),
            )
        )

        def run_diagnostics(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                old_refresh_started.set()
                release_old_refresh.wait(timeout=5.0)
                return failed_report
            return passed_report

        settings_controller = self._make_settings_controller()
        with mock.patch.object(
            windows_diagnostics,
            "run_diagnostics",
            side_effect=run_diagnostics,
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ):
            diag = self.DiagnosticsController(
                settings_controller,
                self._config_root,
            )
            try:
                self.assertTrue(old_refresh_started.wait(timeout=1.0))
                self.assertTrue(
                    settings_controller.selectAndPersistOutputEndpoint(
                        "CABLE Input",
                        "Windows WASAPI",
                    )
                )
            finally:
                release_old_refresh.set()

            self.assertTrue(
                self._pump_until(
                    lambda: len(calls) >= 2 and not diag.isRefreshing
                )
            )

        self.assertEqual(calls[-1]["saved_output_name"], "CABLE Input")
        self.assertEqual(calls[-1]["saved_output_host_api"], "Windows WASAPI")
        output_result = next(
            row
            for row in diag.checkResults
            if row["checkId"] == "output_endpoint"
        )
        self.assertEqual(output_result["status"], "pass")

    def test_check_results_never_contain_a_placeholder_raw_path_or_address(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        for row in diag.checkResults:
            self.assertNotIn("VID_", row["detail"])
            self.assertNotIn("\\\\?\\", row["detail"])

    def test_unexpected_report_failure_clears_stale_results_and_shows_a_page_error(self):
        # XRBM-031 RETRY 1 item 2: a background-thread report failure (e.g.
        # windows_diagnostics.run_diagnostics() itself raising, despite its
        # own per-check isolation) must never leave a PREVIOUS successful
        # run's rows on screen looking current, and must surface a clear,
        # page-level error - not only a driver-card message below the fold.
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))
        self.assertEqual(len(diag.checkResults), 5)  # a real prior run populated these
        self.assertEqual(diag.diagnosticsErrorMessage, "")

        with mock.patch.object(
            windows_diagnostics, "run_diagnostics", side_effect=RuntimeError("boom")
        ):
            diag.refreshDiagnostics()
            self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))

        self.assertEqual(diag.checkResults, [])
        self.assertNotEqual(diag.diagnosticsErrorMessage, "")
        self.assertIn("重新检测", diag.diagnosticsErrorMessage)

    def test_successful_refresh_after_a_failure_clears_the_page_error(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            windows_diagnostics, "run_diagnostics", side_effect=RuntimeError("boom")
        ):
            diag.refreshDiagnostics()
            self._pump_until(lambda: not diag.isRefreshing)
        self.assertNotEqual(diag.diagnosticsErrorMessage, "")

        diag.refreshDiagnostics()
        self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))
        self.assertEqual(diag.diagnosticsErrorMessage, "")
        self.assertEqual(len(diag.checkResults), 5)

    def test_worker_thread_is_deregistered_once_finished(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        self.assertTrue(
            self._pump_until(lambda: len(qt_settings_app._diagnostics_threads) == 0)
        )

    def test_repeated_refresh_click_is_ignored_while_a_check_is_already_running(self):
        release_event = threading.Event()
        call_count = {"n": 0}

        def _blocking_run_diagnostics(**kwargs):
            call_count["n"] += 1
            release_event.wait(timeout=5.0)
            return windows_diagnostics.DiagnosticsReport(checks=())

        settings_controller = self._make_settings_controller()
        with mock.patch.object(
            windows_diagnostics, "run_diagnostics", side_effect=_blocking_run_diagnostics
        ):
            diag = self.DiagnosticsController(settings_controller, self._config_root)
            # __init__ already started one worker, currently blocked on
            # release_event - both of these must be no-ops, never a second
            # concurrent call into the (blocking) fake.
            diag.refreshDiagnostics()
            diag.refreshDiagnostics()
            release_event.set()
            self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))
        self.assertEqual(call_count["n"], 1)

    def test_bridge_connection_automatically_refreshes_stale_diagnostics(self):
        call_count = {"n": 0}

        def _run_diagnostics(**kwargs):
            call_count["n"] += 1
            return windows_diagnostics.DiagnosticsReport(checks=())

        settings_controller = self._make_settings_controller()
        with mock.patch.object(
            windows_diagnostics,
            "run_diagnostics",
            side_effect=_run_diagnostics,
        ):
            diag = self.DiagnosticsController(settings_controller, self._config_root)
            self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))
            self.assertEqual(call_count["n"], 1)

            settings_controller._set_bridge_connected(True)
            self.assertTrue(
                self._pump_until(
                    lambda: call_count["n"] == 2 and not diag.isRefreshing
                )
            )

        self.assertEqual(call_count["n"], 2)

    def test_bridge_connection_refresh_waits_for_the_active_check(self):
        release_first = threading.Event()
        state = {"calls": 0, "active": 0, "max_active": 0}

        def _run_diagnostics(**kwargs):
            state["calls"] += 1
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
            try:
                if state["calls"] == 1:
                    release_first.wait(timeout=5.0)
                return windows_diagnostics.DiagnosticsReport(checks=())
            finally:
                state["active"] -= 1

        settings_controller = self._make_settings_controller()
        with mock.patch.object(
            windows_diagnostics,
            "run_diagnostics",
            side_effect=_run_diagnostics,
        ):
            diag = self.DiagnosticsController(settings_controller, self._config_root)
            self.assertTrue(diag.isRefreshing)
            settings_controller._set_bridge_connected(True)
            self.app.processEvents()
            self.assertEqual(state["calls"], 1)

            release_first.set()
            self.assertTrue(
                self._pump_until(
                    lambda: state["calls"] == 2 and not diag.isRefreshing
                )
            )

        self.assertEqual(state["calls"], 2)
        self.assertEqual(state["max_active"], 1)

    def test_no_worker_thread_survives_after_completion(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        self._pump_until(lambda: len(qt_settings_app._diagnostics_threads) == 0)
        for thread in list(qt_settings_app._diagnostics_threads):
            self.assertFalse(thread.is_alive())

    def test_refresh_diagnostics_refuses_to_start_once_shutdown_has_begun(self):
        # XRBM-031 RETRY 2: once process shutdown is flagged, a "重新检测"
        # click (or anything else calling refreshDiagnostics()) must be a
        # no-op - there is nothing left alive to usefully deliver a result
        # to, and starting a new thread this late only works against the
        # atexit hook's own bounded join.
        settings_controller = self._make_settings_controller()
        empty_report = windows_diagnostics.DiagnosticsReport(checks=())
        with mock.patch.object(
            windows_diagnostics, "run_diagnostics", return_value=empty_report
        ):
            diag = self.DiagnosticsController(settings_controller, self._config_root)
            self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))
            self.assertTrue(
                self._pump_until(
                    lambda: len(qt_settings_app._diagnostics_threads) == 0
                )
            )

        qt_settings_app._diagnostics_shutdown_event.set()
        diag.refreshDiagnostics()
        # Give any (incorrectly) started worker a real chance to flip
        # isRefreshing/register itself before asserting neither happened.
        self.app.processEvents()
        self.assertFalse(diag.isRefreshing)
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0)

    def test_worker_already_running_skips_emit_once_shutdown_begins_mid_run(self):
        # XRBM-031 RETRY 2: a worker that was already running when shutdown
        # began must notice the flag and skip delivering its result,
        # rather than emitting into a DiagnosticsController/Qt runtime that
        # may already be mid-teardown by the time it finishes.
        release_event = threading.Event()

        def _blocking_run_diagnostics(**kwargs):
            release_event.wait(timeout=5.0)
            return windows_diagnostics.DiagnosticsReport(checks=())

        settings_controller = self._make_settings_controller()
        with mock.patch.object(
            windows_diagnostics, "run_diagnostics", side_effect=_blocking_run_diagnostics
        ):
            diag = self.DiagnosticsController(settings_controller, self._config_root)
            # __init__ already started one worker, currently blocked.
            self.assertTrue(diag.isRefreshing)

            qt_settings_app._diagnostics_shutdown_event.set()
            release_event.set()
            # The worker still finishes and deregisters itself (proven via
            # the registry, since the - correctly skipped - emit means
            # isRefreshing/checkResults are never touched by
            # _on_diagnostics_ready and so cannot be used as the signal
            # here).
            self.assertTrue(
                self._pump_until(lambda: len(qt_settings_app._diagnostics_threads) == 0)
            )
        # The skipped emit is exactly why these are still in their
        # constructed-but-never-updated state.
        self.assertTrue(diag.isRefreshing)
        self.assertEqual(diag.checkResults, [])

    def test_registry_is_cleaned_up_even_if_emit_raises(self):
        # XRBM-031 RETRY 2: a receiver/Qt runtime that is already tearing
        # down could still make the emit call itself raise (the shutdown-
        # flag check narrows this window but cannot close it perfectly) -
        # the worker thread must still deregister itself from
        # _diagnostics_threads regardless, via its `finally` block.
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        self._pump_until(lambda: len(qt_settings_app._diagnostics_threads) == 0)

        with mock.patch.object(
            diag, "_emit_diagnostics_ready", side_effect=RuntimeError("boom")
        ):
            diag.refreshDiagnostics()
            self.assertTrue(
                self._pump_until(lambda: len(qt_settings_app._diagnostics_threads) == 0)
            )
        # The worker thread itself never crashed the process/left a
        # dangling registry entry despite the injected emit failure.
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0)

    def test_shutdown_helper_actually_kills_a_hanging_ble_diagnostics_subprocess_and_worker_never_emits(self):
        # XRBM-035 RETRY 1: end-to-end reproduction of the real Windows CI
        # crash cause - a hung WinRT BLE discovery still running when the
        # process started exiting - now using the REAL, unmodified
        # windows_diagnostics.run_diagnostics()/check_ble_candidate()/
        # _discover_ble_candidates_sync()/_run_ble_diagnostics_subprocess()
        # call chain. Only the CHILD PROCESS COMMAND itself is replaced
        # (build_ble_diagnostics_subprocess_command()) with one that spawns
        # a genuine, artificially-hanging OS process instead of the real
        # motedeck entrypoint - discovery still runs in a real, separate
        # process, and the real terminate()/kill()/wait() escalation this
        # RETRY exists for is exercised for real, through the production
        # _shutdown_diagnostics_workers() helper - the same one
        # run_settings_window() and the real QML load probe both call.
        started_marker = Path(self._tmpdir.name) / "ble-child-started"
        hang_script = (
            "from pathlib import Path\nimport time\n"
            f"Path({str(started_marker)!r}).write_text('started')\n"
            "time.sleep(120)\n"
        )

        def _fake_command(result_path, **kwargs):
            return [sys.executable, "-c", hang_script]

        settings_controller = self._make_settings_controller()
        with mock.patch.object(
            windows_diagnostics, "build_ble_diagnostics_subprocess_command", _fake_command
        ), mock.patch.object(
            # Explicitly exercise the unselected discovery route. The panel
            # now passes an active-remote key; an empty key short-circuits
            # before the child we intend to cancel can ever be launched.
            self.SettingsController, "activeRemoteKey", property(lambda _self: None)
        ):
            diag = self.DiagnosticsController(settings_controller, self._config_root)
            self.assertTrue(diag.isRefreshing)
            self.app.processEvents()

            # A real child receipt, not a fixed sleep or a mocked worker,
            # proves shutdown is actually cancelling an in-flight process.
            self.assertTrue(self._pump_until(started_marker.exists))
            self.assertTrue(diag.isRefreshing)

            started = time.monotonic()
            qt_settings_app._shutdown_diagnostics_workers()
            elapsed = time.monotonic() - started

        self.assertLess(
            elapsed,
            qt_settings_app._DIAGNOSTICS_THREAD_JOIN_TIMEOUT_SECONDS + 1.0,
            "shutdown must bound-wait, not hang on the killed worker",
        )
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0, "the worker thread must have finished")
        # The worker was cancelled before it could finish - its (never
        # produced) result must never have been emitted, matching the
        # never-emit-after-shutdown contract the RETRY 2 tests above cover
        # for the non-hanging case.
        self.assertTrue(diag.isRefreshing)
        self.assertEqual(diag.checkResults, [])

    def test_shutdown_helper_kills_a_hanging_vb_cable_child(self):
        hang_script = "import time\ntime.sleep(120)\n"

        def _fake_command(request_path, result_path, **kwargs):
            return [sys.executable, "-c", hang_script]

        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))

        with mock.patch.object(
            settings_controller, "_get_bridge_launch_busy", return_value=False
        ), mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=False
        ), mock.patch.object(
            windows_diagnostics,
            "build_vb_cable_loopback_subprocess_command",
            _fake_command,
        ):
            diag.testVbCableChannel()
            self.assertTrue(diag.vbCableTestRunning)
            time.sleep(0.2)

            started = time.monotonic()
            qt_settings_app._shutdown_diagnostics_workers()
            elapsed = time.monotonic() - started

        self.assertLess(
            elapsed,
            qt_settings_app._DIAGNOSTICS_THREAD_JOIN_TIMEOUT_SECONDS + 1.0,
        )
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0)
        self.assertFalse(qt_settings_app._vb_cable_test_active_event.is_set())
        # Shutdown suppresses the result signal, so the now-closing UI is
        # never updated from the worker after Qt teardown has begun.
        self.assertTrue(diag.vbCableTestRunning)

    def test_select_detected_cable_input_persists_via_settings_controller(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        endpoint = audio_output.AudioEndpoint(name="CABLE Input", host_api="Windows WASAPI")
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=[endpoint]
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ):
            result = diag.selectDetectedCableInputAsOutput()

        self.assertTrue(result)
        self.assertTrue(self._pump_until(lambda: not diag.driverActionRunning))
        self.assertIn("CABLE Input", diag.driverStatusMessage)
        # Persisted for real - reloading config from disk shows the change.
        reloaded = config.load_config(config.config_path(self._config_root))
        self.assertEqual(reloaded["output_endpoint_name"], "CABLE Input")
        self.assertEqual(reloaded["output_endpoint_host_api"], "Windows WASAPI")

    def test_select_detected_cable_input_fails_closed_when_none_found(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(audio_output, "enumerate_output_endpoints", return_value=[]):
            result = diag.selectDetectedCableInputAsOutput()

        self.assertTrue(result)
        self.assertTrue(self._pump_until(lambda: not diag.driverActionRunning))
        self.assertIn("未找到", diag.driverErrorMessage)

    def test_select_detected_cable_input_refuses_to_start_during_exit(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        settings_controller._application_exit_intent.set()

        with mock.patch.object(
            audio_output,
            "enumerate_output_endpoints",
        ) as enumerate_endpoints:
            self.assertFalse(diag.selectDetectedCableInputAsOutput())

        enumerate_endpoints.assert_not_called()
        self.assertFalse(diag.driverActionRunning)
        self.assertFalse(qt_settings_app._driver_action_active_event.is_set())

    def test_select_detected_cable_input_refuses_bridge_and_endpoint_work(self):
        blockers = (
            (
                "bridge_launch",
                lambda controller: controller._set_bridge_launch_phase("starting"),
                lambda controller: controller._set_bridge_launch_phase("idle"),
            ),
            (
                "endpoint_preflight",
                lambda controller: setattr(controller, "_endpoint_preflight_busy", True),
                lambda controller: setattr(controller, "_endpoint_preflight_busy", False),
            ),
        )

        for name, start, stop in blockers:
            with self.subTest(name=name):
                settings_controller = self._make_settings_controller()
                diag = self.DiagnosticsController(
                    settings_controller, self._config_root
                )
                self._pump_until(lambda: not diag.isRefreshing)
                start(settings_controller)
                try:
                    with mock.patch.object(
                        audio_output, "enumerate_output_endpoints"
                    ) as enumerate_endpoints:
                        self.assertFalse(diag.selectDetectedCableInputAsOutput())
                finally:
                    stop(settings_controller)

                enumerate_endpoints.assert_not_called()
                self.assertFalse(diag.driverActionRunning)

    def test_select_detected_cable_input_reports_an_honest_error_on_persistence_failure(self):
        # XRBM-031 RETRY 1 item 3: a config persistence failure must never
        # raise out of this Slot, must never be reported as a successful
        # save, and must never expose a local path/device identifier.
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        endpoint = audio_output.AudioEndpoint(name="CABLE Input", host_api="Windows WASAPI")
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=[endpoint]
        ):
            with mock.patch.object(
                settings_controller,
                "_select_and_persist_output_endpoint",
                side_effect=RuntimeError("boom"),
            ):
                result = diag.selectDetectedCableInputAsOutput()

        self.assertTrue(result)
        self.assertTrue(self._pump_until(lambda: not diag.driverActionRunning))
        self.assertNotIn("boom", diag.driverErrorMessage)
        self.assertEqual(diag.driverStatusMessage, "")
        error_lower = diag.driverErrorMessage.lower()
        self.assertNotIn(str(self._config_root).lower(), error_lower)

    def test_select_detected_cable_input_reports_an_honest_error_when_persistence_returns_false(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        endpoint = audio_output.AudioEndpoint(name="CABLE Input", host_api="Windows WASAPI")
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=[endpoint]
        ):
            with mock.patch.object(
                settings_controller,
                "_select_and_persist_output_endpoint",
                return_value=False,
            ):
                result = diag.selectDetectedCableInputAsOutput()

        self.assertTrue(result)
        self.assertTrue(self._pump_until(lambda: not diag.driverActionRunning))
        self.assertNotEqual(diag.driverErrorMessage, "")
        self.assertEqual(diag.driverStatusMessage, "")

    def test_select_detected_cable_input_fails_closed_when_ambiguous(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        endpoints = [
            audio_output.AudioEndpoint(name="CABLE Input", host_api="A"),
            audio_output.AudioEndpoint(name="CABLE Input", host_api="B"),
        ]
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ):
            result = diag.selectDetectedCableInputAsOutput()

        self.assertTrue(result)
        self.assertTrue(self._pump_until(lambda: not diag.driverActionRunning))
        self.assertIn("请在语音页", diag.driverErrorMessage)

    def test_select_detected_cable_input_prefers_wasapi_over_directsound(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        endpoints = [
            audio_output.AudioEndpoint(
                name="CABLE Input", host_api="Windows DirectSound"
            ),
            audio_output.AudioEndpoint(name="CABLE Input", host_api="Windows WASAPI"),
        ]
        with mock.patch.object(
            audio_output, "enumerate_output_endpoints", return_value=endpoints
        ), mock.patch.object(
            qt_settings_app.windows_diagnostics,
            "preflight_output_endpoint_isolated",
        ):
            result = diag.selectDetectedCableInputAsOutput()

        self.assertTrue(result)
        self.assertTrue(self._pump_until(lambda: not diag.driverActionRunning))
        reloaded = config.load_config(config.config_path(self._config_root))
        self.assertEqual(reloaded["output_endpoint_host_api"], "Windows WASAPI")

    def test_vb_cable_channel_test_delivers_success_back_to_the_gui_thread(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        result = windows_diagnostics.CheckResult(
            "vb_cable_loopback",
            "VB-CABLE 本地通道",
            windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
            windows_diagnostics.CheckStatus.PASS,
            "测试信号已到达；不代表输入法已经识别文字。",
        )

        with mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=False
        ), mock.patch.object(
            windows_diagnostics, "check_vb_cable_loopback_isolated", return_value=result
        ):
            diag.testVbCableChannel()
            self.assertTrue(diag.vbCableTestRunning)
            self.assertTrue(self._pump_until(lambda: not diag.vbCableTestRunning))

        self.assertEqual(diag.vbCableTestStatus, "pass")
        self.assertIn("不代表输入法", diag.vbCableTestMessage)

    def test_refresh_invalidates_an_old_vb_cable_success(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        diag._on_vb_cable_test_ready(
            windows_diagnostics.CheckResult(
                "vb_cable_loopback",
                "VB-CABLE 本地通道",
                windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
                windows_diagnostics.CheckStatus.PASS,
                "OLD_PASS",
            )
        )
        self.assertEqual(diag.vbCableTestStatus, "pass")

        with mock.patch.object(
            windows_diagnostics,
            "run_diagnostics",
            return_value=windows_diagnostics.DiagnosticsReport(checks=()),
        ):
            diag.refreshDiagnostics()
            self.assertEqual(diag.vbCableTestStatus, "idle")
            self.assertEqual(diag.vbCableTestMessage, "")
            self.assertTrue(self._pump_until(lambda: not diag.isRefreshing))

    def test_endpoint_selection_change_invalidates_an_old_vb_cable_success(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        diag._on_vb_cable_test_ready(
            windows_diagnostics.CheckResult(
                "vb_cable_loopback",
                "VB-CABLE 本地通道",
                windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
                windows_diagnostics.CheckStatus.PASS,
                "OLD_PASS",
            )
        )

        settings_controller.selectedEndpointIndexChanged.emit()

        self.assertEqual(diag.vbCableTestStatus, "idle")
        self.assertEqual(diag.vbCableTestMessage, "")

    def test_vb_cable_channel_test_rejects_a_running_bridge(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=True
        ), mock.patch.object(
            windows_diagnostics, "check_vb_cable_loopback_isolated"
        ) as loopback:
            diag.testVbCableChannel()

        self.assertFalse(diag.vbCableTestRunning)
        self.assertEqual(diag.vbCableTestStatus, "fail")
        self.assertIn("临时停止", diag.vbCableTestMessage)
        loopback.assert_not_called()

    def test_vb_cable_channel_test_temporarily_stops_and_restores_bridge(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        loopback_result = windows_diagnostics.CheckResult(
            "vb_cable_loopback",
            "VB-CABLE 本地通道",
            windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
            windows_diagnostics.CheckStatus.PASS,
            "测试信号已到达。",
        )
        restart_result = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.STARTED,
            command=("RemoteMicRC003.exe", "--bridge"),
        )

        with mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=True
        ), mock.patch.object(
            bridge_control_windows,
            "request_bridge_exit",
            return_value=bridge_control_windows.BridgeExitResult(True, True),
        ), mock.patch.object(
            windows_diagnostics,
            "check_vb_cable_loopback_isolated",
            return_value=loopback_result,
        ), mock.patch.object(
            bridge_launcher,
            "launch_in_process_bridge",
            return_value=restart_result,
        ) as restart:
            diag.testVbCableChannelWithBridgeRestart()
            self.assertTrue(diag.vbCableTestRunning)
            self.assertTrue(self._pump_until(lambda: not diag.vbCableTestRunning))

        restart.assert_called_once_with()
        self.assertEqual(diag.vbCableTestStatus, "pass")
        self.assertIn("自动恢复", diag.vbCableTestMessage)
        self.assertFalse(diag.vbCableBridgeRecoveryNeeded)

    def test_vb_cable_channel_test_exposes_manual_recovery_when_restart_fails(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        loopback_result = windows_diagnostics.CheckResult(
            "vb_cable_loopback",
            "VB-CABLE 本地通道",
            windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
            windows_diagnostics.CheckStatus.PASS,
            "测试信号已到达。",
        )
        restart_result = bridge_launcher.LaunchResult(
            outcome=bridge_launcher.LaunchOutcome.LAUNCH_FAILED,
            command=(),
            error="denied",
        )

        with mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=True
        ), mock.patch.object(
            bridge_control_windows,
            "request_bridge_exit",
            return_value=bridge_control_windows.BridgeExitResult(True, True),
        ), mock.patch.object(
            windows_diagnostics,
            "check_vb_cable_loopback_isolated",
            return_value=loopback_result,
        ), mock.patch.object(
            bridge_launcher,
            "launch_in_process_bridge",
            return_value=restart_result,
        ):
            diag.testVbCableChannelWithBridgeRestart()
            self.assertTrue(self._pump_until(lambda: not diag.vbCableTestRunning))

        self.assertEqual(diag.vbCableTestStatus, "fail")
        self.assertTrue(diag.vbCableBridgeRecoveryNeeded)
        self.assertIn("未能自动恢复", diag.vbCableTestMessage)

    def test_manual_vb_cable_recovery_clears_the_stale_recovery_action(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        settings_controller._set_bridge_running(False)
        diag._set_vb_cable_bridge_recovery_needed(True)
        diag._set_vb_cable_test_state(
            "fail",
            "声音通道正常，但遥控器服务未能自动恢复",
            running=False,
        )

        settings_controller._set_bridge_running(True)

        self.assertFalse(diag.vbCableBridgeRecoveryNeeded)
        self.assertEqual(diag.vbCableTestStatus, "idle")
        self.assertEqual(
            diag.vbCableTestMessage,
            "遥控器服务已重新启动；请重新测试声音通道",
        )

    def test_vb_cable_channel_test_does_not_run_when_graceful_stop_fails(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=True
        ), mock.patch.object(
            bridge_control_windows,
            "request_bridge_exit",
            return_value=bridge_control_windows.BridgeExitResult(
                True, False, "服务未停止"
            ),
        ), mock.patch.object(
            windows_diagnostics, "check_vb_cable_loopback_isolated"
        ) as loopback:
            diag.testVbCableChannelWithBridgeRestart()
            self.assertTrue(self._pump_until(lambda: not diag.vbCableTestRunning))

        self.assertEqual(diag.vbCableTestStatus, "fail")
        self.assertIn("服务未停止", diag.vbCableTestMessage)
        self.assertFalse(diag.vbCableBridgeRecoveryNeeded)
        loopback.assert_not_called()

    def test_vb_cable_channel_test_recovers_when_graceful_stop_raises(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=True
        ), mock.patch.object(
            bridge_control_windows,
            "request_bridge_exit",
            side_effect=OSError("simulated stop failure"),
        ), mock.patch.object(
            windows_diagnostics, "check_vb_cable_loopback_isolated"
        ) as loopback:
            diag.testVbCableChannelWithBridgeRestart()
            self.assertTrue(diag.vbCableTestRunning)
            self.assertTrue(self._pump_until(lambda: not diag.vbCableTestRunning))

        self.assertEqual(diag.vbCableTestStatus, "fail")
        self.assertIn("无法临时停止", diag.vbCableTestMessage)
        self.assertFalse(diag.vbCableBridgeRecoveryNeeded)
        self.assertFalse(qt_settings_app._vb_cable_test_active_event.is_set())
        loopback.assert_not_called()

    def test_vb_cable_channel_test_rejects_a_bridge_launch_in_progress(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            settings_controller, "_get_bridge_launch_busy", return_value=True
        ), mock.patch.object(
            windows_diagnostics, "check_vb_cable_loopback_isolated"
        ) as loopback:
            diag.testVbCableChannel()

        self.assertFalse(diag.vbCableTestRunning)
        self.assertEqual(diag.vbCableTestStatus, "fail")
        self.assertIn("正在启动", diag.vbCableTestMessage)
        loopback.assert_not_called()

    def test_vb_cable_channel_test_rejects_a_driver_action_in_progress(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        diag._set_driver_action_running(True)

        try:
            with mock.patch.object(
                windows_diagnostics, "check_vb_cable_loopback_isolated"
            ) as loopback:
                diag.testVbCableChannel()
        finally:
            diag._set_driver_action_running(False)

        self.assertFalse(diag.vbCableTestRunning)
        self.assertEqual(diag.vbCableTestStatus, "fail")
        self.assertIn("输出端点正在处理", diag.vbCableTestMessage)
        loopback.assert_not_called()

    def test_vb_cable_channel_test_rejects_voice_hotkey_work_in_progress(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        settings_controller._voice_hotkey_busy = True

        with mock.patch.object(
            windows_diagnostics, "check_vb_cable_loopback_isolated"
        ) as loopback:
            diag.testVbCableChannel()

        self.assertFalse(diag.vbCableTestRunning)
        self.assertEqual(diag.vbCableTestStatus, "fail")
        self.assertIn("语音快捷键正在处理", diag.vbCableTestMessage)
        loopback.assert_not_called()

    def test_vb_cable_channel_test_and_refresh_are_mutually_exclusive(self):
        release_event = threading.Event()
        call_count = {"n": 0}

        def _blocking_check(*_args, **_kwargs):
            call_count["n"] += 1
            release_event.wait(timeout=5.0)
            return windows_diagnostics.CheckResult(
                "vb_cable_loopback",
                "VB-CABLE 本地通道",
                windows_diagnostics.CheckGroup.OPTIONAL_DRIVER,
                windows_diagnostics.CheckStatus.FAIL,
                "未收到测试信号。",
            )

        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        with mock.patch.object(
            settings_controller, "_refresh_bridge_status", return_value=False
        ), mock.patch.object(
            windows_diagnostics,
            "check_vb_cable_loopback_isolated",
            side_effect=_blocking_check,
        ), mock.patch.object(
            windows_diagnostics, "run_diagnostics", wraps=windows_diagnostics.run_diagnostics
        ) as refresh:
            diag.testVbCableChannel()
            self.assertTrue(diag.vbCableTestRunning)
            self.assertFalse(settings_controller.saveSettings())
            self.assertIn("通道测试正在运行", settings_controller.errorMessage)
            diag.testVbCableChannel()
            diag.refreshDiagnostics()
            self.assertFalse(diag.isRefreshing)
            release_event.set()
            self.assertTrue(self._pump_until(lambda: not diag.vbCableTestRunning))

        self.assertEqual(call_count["n"], 1)
        refresh.assert_not_called()

    def test_vb_cable_channel_test_refuses_to_start_after_shutdown(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)
        qt_settings_app._diagnostics_shutdown_event.set()

        with mock.patch.object(
            windows_diagnostics, "check_vb_cable_loopback_isolated"
        ) as loopback:
            diag.testVbCableChannel()

        self.assertFalse(diag.vbCableTestRunning)
        loopback.assert_not_called()

    def test_launch_vb_cable_setup_reports_bundle_not_found_as_an_error(self):
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            vb_cable_bundle,
            "prepare_and_launch_vendor_setup",
            side_effect=vb_cable_bundle.BundleNotFoundError("no bundle"),
        ):
            diag.launchVbCableSetup()

        self.assertIn("未找到", diag.driverErrorMessage)

    def test_launch_vb_cable_setup_reports_uac_cancellation_as_neutral_info_not_error_or_success(self):
        # XRBM-031 RETRY 1 item 7: a UAC cancellation must never render in
        # the success/green color (driverStatusMessage) - it is neutral
        # informational text (driverInfoMessage) instead.
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            vb_cable_bundle,
            "prepare_and_launch_vendor_setup",
            side_effect=vb_cable_bundle.UacCancelledError("用户取消了 UAC 提升请求；未安装任何内容。"),
        ):
            diag.launchVbCableSetup()

        self.assertEqual(diag.driverErrorMessage, "")
        self.assertEqual(diag.driverStatusMessage, "")
        self.assertIn("取消", diag.driverInfoMessage)

    def test_launch_vb_cable_setup_success_is_neutral_info_never_claims_installation_succeeded(self):
        # XRBM-031 RETRY 1 item 7: launching the vendor UI is informational
        # (driverInfoMessage), not a completed success (driverStatusMessage)
        # - only a later endpoint recheck can confirm an actual install.
        settings_controller = self._make_settings_controller()
        diag = self.DiagnosticsController(settings_controller, self._config_root)
        self._pump_until(lambda: not diag.isRefreshing)

        with mock.patch.object(
            vb_cable_bundle, "prepare_and_launch_vendor_setup", return_value=None
        ):
            diag.launchVbCableSetup()

        self.assertEqual(diag.driverErrorMessage, "")
        self.assertEqual(diag.driverStatusMessage, "")
        self.assertIn("重新检查", diag.driverInfoMessage)
        self.assertNotIn("安装成功", diag.driverInfoMessage)


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class RunSettingsWindowShutdownCoverageTests(unittest.TestCase):
    """XRBM-035 RETRY 1 P2/E: ``run_settings_window()``'s production
    shutdown contract must cover every exit path starting right after
    both controllers are constructed, not only ``app.exec()`` returning.
    ``SettingsController`` already owns endpoint/program workers at that
    point; diagnostics are deferred until QML reports its first frame.
    Drives the REAL function end to end (never a source-level/AST proxy) -
    only the Qt WINDOW plumbing (``QGuiApplication``/``QQmlApplicationEngine``
    /``QQuickStyle``/``QUrl``/``qmlRegisterSingletonInstance``) is replaced
    with small, fully-controllable fakes (real PySide6/shiboken C++ types
    are not reliably monkeypatchable, and no real QML window needs to exist
    to prove this contract) - ``ButtonMappingModel``/``SettingsController``/
    ``DiagnosticsController`` stay the REAL classes ``_load_qt_classes()``
    itself already produced, so their cleanup methods and worker lifecycle
    remain the production implementations.
    """

    def setUp(self):
        from motedeck import owned_diagnostic_process

        # Keep this test of shutdown ordering independent of status-file latency.
        self.enterContext(without_mouse_status_disk_writes())
        # A simulated final exit must not close admission for later tests.
        self.enterContext(mock.patch.object(owned_diagnostic_process, "_closing", threading.Event()))
        # Window plumbing/cleanup tests do not exercise host audio enumeration.
        # sys.platform is mocked in some cases and is process-global, including
        # real background threads. Do not import PortAudio through that mock.
        endpoints_patch = mock.patch.object(
            qt_settings_app.audio_output, "enumerate_output_endpoints", return_value=[]
        )
        endpoints_patch.start()
        self.addCleanup(endpoints_patch.stop)
        # These tests deliberately fake win32 to reach native window
        # wiring; do not touch Windows startup registry or ownership.
        for name in ("read_startup_state", "rebind_owned_frozen_startup"):
            self.enterContext(mock.patch.object(
                qt_settings_app.startup_windows, name,
                return_value=qt_settings_app.startup_windows.StartupState(False),
            ))
        # Fake windows must not create native events against arbitrary HWNDs.
        register_patch = mock.patch.object(
            qt_settings_app.single_instance, "register_settings_window_restore_event",
            return_value=True,
        )
        release_patch = mock.patch.object(
            qt_settings_app.single_instance, "release_settings_window_restore_event",
        )
        self.restore_register = register_patch.start()
        self.restore_release = release_patch.start()
        self.addCleanup(register_patch.stop)
        self.addCleanup(release_patch.stop)
        self._tmpdir = tempfile.TemporaryDirectory()
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "LOCALAPPDATA": self._tmpdir.name,
                "RC003_DISABLE_LIVE_INPUT": "1",
            },
        )
        self._env_patch.start()
        self._mouse_controllers = []
        qt_settings_app._diagnostics_shutdown_event.clear()
        # 按键页悬浮中继、渲染后端探测与品牌图标应用都属于窗口管道件：
        # 这些用例的假窗口不是真 QObject（也没有真 QGuiApplication——真
        # QIcon/QPixmap 会在无 GUI 应用的进程里直接崩溃），与本类的关闭
        # 契约无关，按类注释的口径一并换成可控桩。
        relay_patch = mock.patch.object(
            qt_settings_app,
            "_install_mapping_editor_hover_relay",
            return_value=None,
        )
        relay_patch.start()
        self.addCleanup(relay_patch.stop)
        renderer_patch = mock.patch.object(
            qt_settings_app, "_prefer_opengl_renderer", return_value=None
        )
        renderer_patch.start()
        self.addCleanup(renderer_patch.stop)
        icon_patch = mock.patch.object(
            qt_settings_app, "_apply_application_icon", return_value=None
        )
        icon_patch.start()
        self.addCleanup(icon_patch.stop)

    def tearDown(self):
        try:
            # Runtime shutdown is bounded for UI responsiveness. The fixture
            # must join its workers before deleting their configuration root.
            for controller in self._mouse_controllers:
                self.assertTrue(controller.shutdown(timeout=5.0), "mouse worker did not stop")
        finally:
            qt_settings_app._diagnostics_shutdown_event.clear()
            logger = logging.getLogger(qt_settings_app.logging_setup.LOGGER_NAME)
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)
            qt_settings_app.logging_setup._configured = False
            self._env_patch.stop()
        self._tmpdir.cleanup()

    def _fake_classes(self, *, load_side_effect=None, root_objects=None, exec_return=0):
        real_classes = qt_settings_app._load_qt_classes()
        root_objects = [] if root_objects is None else root_objects

        class _FakeEngine:
            def addImportPath(self, path):
                pass

            def load(self, url):
                if load_side_effect is not None:
                    raise load_side_effect

            def rootObjects(self):
                return root_objects

        class _FakeApp:
            def __init__(self, argv=None):
                self.aboutToQuit = mock.Mock()

            @staticmethod
            def instance():
                return None

            def exec(self):
                return exec_return

            def quit(self):
                pass

        class _FakeQQuickStyle:
            @staticmethod
            def setStyle(name):
                pass

        class _FakeQUrl:
            @staticmethod
            def fromLocalFile(path):
                return path

        fake_classes = dict(real_classes)
        fake_classes["QGuiApplication"] = _FakeApp
        fake_classes["QQmlApplicationEngine"] = _FakeEngine
        fake_classes["QQuickStyle"] = _FakeQQuickStyle
        fake_classes["QUrl"] = _FakeQUrl

        def record_singleton(_cls, _uri, _major, _minor, name, instance):
            if name == "MouseControlController":
                self._mouse_controllers.append(instance)

        fake_classes["qmlRegisterSingletonInstance"] = record_singleton
        return fake_classes

    def test_engine_load_raising_still_runs_the_production_shutdown_helper(self):
        fake_classes = self._fake_classes(load_side_effect=RuntimeError("simulated engine.load() failure"))
        with mock.patch.object(qt_settings_app, "_load_qt_classes", return_value=fake_classes):
            with mock.patch.object(
                qt_settings_app,
                "_shutdown_diagnostics_workers",
                wraps=qt_settings_app._shutdown_diagnostics_workers,
            ) as shutdown_spy:
                with self.assertRaises(RuntimeError):
                    qt_settings_app.run_settings_window()

        shutdown_spy.assert_called()
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0)

    def test_empty_root_objects_still_runs_the_production_shutdown_helper(self):
        fake_classes = self._fake_classes(root_objects=[])
        with mock.patch.object(qt_settings_app, "_load_qt_classes", return_value=fake_classes):
            with mock.patch.object(
                qt_settings_app,
                "_shutdown_diagnostics_workers",
                wraps=qt_settings_app._shutdown_diagnostics_workers,
            ) as shutdown_spy:
                with self.assertRaises(qt_settings_app.QtUnavailableError):
                    qt_settings_app.run_settings_window()

        shutdown_spy.assert_called()
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0)

    def test_app_exec_returning_normally_still_runs_the_production_shutdown_helper(self):
        fake_classes = self._fake_classes(root_objects=[object()], exec_return=0)
        with mock.patch.object(qt_settings_app, "_load_qt_classes", return_value=fake_classes):
            with mock.patch.object(
                qt_settings_app,
                "_shutdown_diagnostics_workers",
                wraps=qt_settings_app._shutdown_diagnostics_workers,
            ) as shutdown_spy:
                exit_code = qt_settings_app.run_settings_window()

        self.assertEqual(exit_code, 0)
        shutdown_spy.assert_called()
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0)

    def test_loaded_native_window_is_marked_for_duplicate_activation(self):
        class _FakeWindow:
            def winId(self):
                return 4321

        fake_classes = self._fake_classes(root_objects=[_FakeWindow()], exec_return=0)
        with mock.patch.object(
            qt_settings_app, "_load_qt_classes", return_value=fake_classes
        ), mock.patch.object(
            qt_settings_app.sys, "platform", "win32"
        ), mock.patch.object(
            qt_settings_app.single_instance,
            "mark_settings_window",
            return_value=True,
        ) as marker:
            self.assertEqual(qt_settings_app.run_settings_window(), 0)

        marker.assert_called_once_with(4321)
        self.restore_register.assert_called_once_with(4321)
        self.restore_release.assert_called_once_with(4321)

    def test_event_loop_failure_still_releases_restore_channel(self):
        class _FakeWindow:
            def winId(self):
                return 4321

        fake_classes = self._fake_classes(root_objects=[_FakeWindow()])
        with mock.patch.object(qt_settings_app, "_load_qt_classes", return_value=fake_classes), \
             mock.patch.object(qt_settings_app, "_settings_window_handle", return_value=4321), \
             mock.patch.object(qt_settings_app, "_mark_settings_window_for_activation"), \
             mock.patch.object(fake_classes["QGuiApplication"], "exec", side_effect=RuntimeError("event loop failed")):
            with self.assertRaisesRegex(RuntimeError, "event loop failed"):
                qt_settings_app.run_settings_window()
        self.restore_release.assert_called_once_with(4321)

    def test_restore_cleanup_failure_does_not_skip_worker_shutdown(self):
        fake_classes = self._fake_classes(root_objects=[object()])
        self.restore_release.side_effect = OSError("cleanup failed")
        with mock.patch.object(qt_settings_app, "_load_qt_classes", return_value=fake_classes), \
             mock.patch.object(qt_settings_app, "_shutdown_diagnostics_workers") as shutdown:
            self.assertEqual(qt_settings_app.run_settings_window(), 0)
        shutdown.assert_called_once()

    def test_exit_capability_is_marked_before_embedded_runtime_startup(self):
        class _FakeWindow:
            def winId(self):
                return 4321

        events = mock.Mock()
        runtime = object()
        fake_classes = self._fake_classes(root_objects=[_FakeWindow()], exec_return=0)
        with mock.patch.dict(
            os.environ,
            {"RC003_DISABLE_LIVE_INPUT": "0"},
        ), mock.patch.object(
            qt_settings_app, "_load_qt_classes", return_value=fake_classes
        ), mock.patch.object(
            qt_settings_app.sys, "platform", "win32"
        ), mock.patch.object(
            qt_settings_app.element_navigation_runtime,
            "start_embedded_element_navigation",
            side_effect=lambda _app: events.runtime_started() or runtime,
        ), mock.patch.object(
            qt_settings_app.element_navigation_control_windows,
            "bind_embedded_element_navigation",
            side_effect=lambda _runtime: events.runtime_bound(),
        ), mock.patch.object(
            qt_settings_app.single_instance,
            "mark_settings_window",
            side_effect=lambda _hwnd: events.window_marked() or True,
        ):
            self.assertEqual(qt_settings_app.run_settings_window(), 0)

        self.assertEqual(
            events.mock_calls[:3],
            [
                mock.call.window_marked(),
                mock.call.runtime_started(),
                mock.call.runtime_bound(),
            ],
        )

    def test_live_navigation_is_bound_and_shutdown_with_the_desktop_app(self):
        runtime = object()
        fake_classes = self._fake_classes(root_objects=[object()], exec_return=0)
        with mock.patch.dict(
            os.environ,
            {"RC003_DISABLE_LIVE_INPUT": "0"},
        ), mock.patch.object(
            qt_settings_app, "_load_qt_classes", return_value=fake_classes
        ), mock.patch.object(
            qt_settings_app.sys, "platform", "win32"
        ), mock.patch.object(
            qt_settings_app.element_navigation_runtime,
            "start_embedded_element_navigation",
            return_value=runtime,
        ) as start_navigation, mock.patch.object(
            qt_settings_app.element_navigation_control_windows,
            "bind_embedded_element_navigation",
        ) as bind_navigation, mock.patch.object(
            qt_settings_app.element_navigation_control_windows,
            "shutdown_element_navigation",
            return_value=qt_settings_app.element_navigation_control_windows.CommandSendResult.DELIVERED,
        ) as shutdown_navigation:
            self.assertEqual(qt_settings_app.run_settings_window(), 0)

        start_navigation.assert_called_once()
        self.assertIs(start_navigation.call_args.args[0].__class__, fake_classes["QGuiApplication"])
        bind_navigation.assert_called_once_with(runtime)
        shutdown_navigation.assert_called_once_with()

    def test_settings_cleanup_failure_cannot_skip_diagnostics_shutdown(self):
        fake_classes = self._fake_classes(root_objects=[object()], exec_return=0)
        controller_class = fake_classes["SettingsController"]
        cleanup_calls = []
        shutdown_settings = controller_class.shutdownForProcessExit

        def fail_cleanup(instance):
            cleanup_calls.append(instance)
            shutdown_settings(instance)
            raise RuntimeError("simulated settings cleanup failure")

        with mock.patch.object(
            qt_settings_app, "_load_qt_classes", return_value=fake_classes
        ), mock.patch.object(
            controller_class,
            "shutdownForProcessExit",
            new=fail_cleanup,
        ), mock.patch.object(
            qt_settings_app,
            "_shutdown_diagnostics_workers",
            wraps=qt_settings_app._shutdown_diagnostics_workers,
        ) as shutdown_spy:
            with self.assertRaises(RuntimeError):
                qt_settings_app.run_settings_window()

        self.assertEqual(len(cleanup_calls), 1)
        shutdown_spy.assert_called()
        self.assertEqual(len(qt_settings_app._diagnostics_threads), 0)


# Loads the REAL qml/main.qml (not a stand-in snippet) with QT_QPA_
# PLATFORM=offscreen and reports rootObjects()/warnings/window size as
# JSON - run in an isolated subprocess (see OffscreenQmlLoadTests below for
# why: a second QQmlApplicationEngine loading ComboBox-containing QML
# within the SAME process as another engine that already loaded one -
# regardless of matching style - empirically broke with "Type ComboBox
# unavailable" / "TextEditingContextMenu unavailable", a separate QQC2
# per-process-singleton limitation from the FluentWinUI3 Config one
# documented on RenderedContrastTests above).
_APPLICATION_EXIT_PROBE_SCRIPT = r"""
import json
import os
import time
from types import SimpleNamespace

from PySide6.QtCore import QObject, QTimer
from motedeck import qt_settings_app as m
from tests.qt_test_bootstrap import without_mouse_status_disk_writes

original_connect_application_exit = m._connect_application_exit
action = os.environ.get("RC003_EXIT_PROBE_ACTION", "controller")
window_close_actions = {
    "window_close_hide",
    "window_close_quit",
    "window_close_quit_mixed_dirty",
    "window_close_quit_running_bridge",
}
slow_bridge_exit = action == "window_close_quit_running_bridge"
m.single_instance.bridge_instance_running = lambda: slow_bridge_exit
visibility = {
    "after_close": None,
    "during_cleanup": None,
    "unsaved_dialog": None,
    "saved_endpoint_name": None,
}

if slow_bridge_exit:
    def delayed_bridge_exit(**_kwargs):
        time.sleep(0.6)
        return SimpleNamespace(stopped=True, error="")

    m.bridge_control_windows.request_bridge_exit = delayed_bridge_exit


def connect_application_exit_and_schedule(app, controller):
    original_connect_application_exit(app, controller)

    def trigger_exit():
        if action in window_close_actions:
            windows = app.topLevelWindows()
            if not windows:
                app.exit(23)
                return
            if action == "window_close_quit_mixed_dirty":
                endpoint = m.audio_output.AudioEndpoint(
                    name="Migrated Output",
                    host_api="Windows WASAPI",
                )
                controller._endpoint_options = [
                    m.settings_ui._endpoint_display(endpoint)
                ]
                controller._endpoint_values = [endpoint]
                controller._selected_endpoint_index = 0
                controller._mark_settings_dirty()
                controller._model.setActionTextAt(
                    controller._model.index_of("power"),
                    "ctrl+l",
                )
            windows[0].close()
            return
        controller.requestApplicationExit()

    QTimer.singleShot(50, trigger_exit)
    if action == "window_close_hide":
        def finish_hide_probe():
            windows = app.topLevelWindows()
            visibility["after_close"] = (
                windows[0].isVisible() if windows else None
            )
            controller.requestApplicationExit()

        QTimer.singleShot(300, finish_hide_probe)
    if action == "window_close_quit_mixed_dirty":
        def finish_mixed_dirty_probe():
            windows = app.topLevelWindows()
            window = windows[0] if windows else None
            dialog = (
                window.findChild(QObject, "unsavedExitDialog")
                if window is not None
                else None
            )
            visibility["after_close"] = (
                window.isVisible() if window is not None else None
            )
            visibility["unsaved_dialog"] = (
                bool(dialog.property("visible")) if dialog is not None else False
            )
            saved = m.config.load_config(m.config.config_path())
            visibility["saved_endpoint_name"] = saved.get(
                "output_endpoint_name", ""
            )
            controller.requestApplicationExit()

        QTimer.singleShot(300, finish_mixed_dirty_probe)
    if slow_bridge_exit:
        def record_visibility():
            windows = app.topLevelWindows()
            visibility["during_cleanup"] = (
                windows[0].isVisible() if windows else None
            )

        QTimer.singleShot(150, record_visibility)


m._connect_application_exit = connect_application_exit_and_schedule
if action in {
    "window_close_quit",
    "window_close_quit_mixed_dirty",
    "window_close_quit_running_bridge",
}:
    settings = m.config.default_config()
    settings["close_behavior"] = m.config.CLOSE_BEHAVIOR_QUIT
    m.config.save_config(m.config.config_path(), settings)
started = time.monotonic()
with without_mouse_status_disk_writes():
    result = m.run_settings_window(
        start_hidden=action not in window_close_actions
    )
print(json.dumps({
    "action": action,
    "result": result,
    "elapsed": time.monotonic() - started,
    "visible_after_close": visibility["after_close"],
    "visible_during_cleanup": visibility["during_cleanup"],
    "unsaved_dialog": visibility["unsaved_dialog"],
    "saved_endpoint_name": visibility["saved_endpoint_name"],
}))
"""


_QML_LOAD_PROBE_SCRIPT = r"""
import faulthandler
import json
import sys
import threading
import time

# XRBM-034's "engine.warnings connected to a Python callback" theory for
# this probe's 0xC0000005 was disproven by real Windows CI evidence
# (XRBM-034 REPLAN, run 29681031609): a named-callback connect()/
# disconnect() pair still crashed AFTER printing STAGE:connected/loaded/
# disconnected, and faulthandler's own thread dump showed the actual crash
# thread deep inside ble_transport_winrt.discover_candidates()'s WinRT
# await - a background DiagnosticsController worker this script starts
# below, not anything QML-warnings-related. faulthandler.enable() is kept
# (XRBM-035 In-scope item 6) purely as cheap forensic insurance if this
# script ever fails again - it costs nothing on the passing path.
faulthandler.enable()

from motedeck import qt_settings_app as m
from PySide6.QtCore import QMetaObject, QObject

classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle("Basic")
app = QGuiApplication.instance() or QGuiApplication([])
m.single_instance.bridge_instance_running = lambda: False
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(controller, m.config.config_root())
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))

warnings = []
engine.warnings.connect(lambda ws: warnings.extend(ws))
print("STAGE:connected", file=sys.stderr, flush=True)

engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
print("STAGE:loaded", file=sys.stderr, flush=True)

root_objects = engine.rootObjects()
app.processEvents()
initial_settings_dirty = bool(controller.settingsDirty)
tab_bar = root_objects[0].findChild(QObject, "tabBar") if root_objects else None
if tab_bar is not None:
    tab_bar.setProperty("currentIndex", 2)
    app.processEvents()
voice_scroll = (
    root_objects[0].findChild(QObject, "voiceScroll") if root_objects else None
)
voice_page = voice_scroll.parent() if voice_scroll is not None else None
hotkey_before_capture = controller.holdVoiceHotkeyText
hotkey_before_stop_completed = hotkey_before_capture
dialog_opened = False
dialog_visible_before_stop_completed = False
pending_before_stop_completed = ""
dialog_visible_after_stop_completed = False
if voice_page is not None:
    class BlockingHotkeyCapture:
        def __init__(self):
            self.stop_started = threading.Event()
            self.allow_stop = threading.Event()

        def stop(self):
            self.stop_started.set()
            if not self.allow_stop.wait(5.0):
                raise RuntimeError("test capture stop timed out")

    shortcut_dialog = voice_page.findChild(QObject, "voiceShortcutRecorderDialog")
    blocking_capture = BlockingHotkeyCapture()
    controller._hotkey_capture = blocking_capture
    controller._set_input_operation_state("hotkey", "active")
    voice_page.setProperty("voiceRecorderSlot", 1)
    if shortcut_dialog is not None:
        QMetaObject.invokeMethod(shortcut_dialog, "openRecorder")
        app.processEvents()
    dialog_opened = bool(
        shortcut_dialog is not None and shortcut_dialog.property("visible")
    )
    controller.hotkeyCaptured.emit("ctrl+shift+f8")
    stop_deadline = time.monotonic() + 5.0
    while not blocking_capture.stop_started.is_set() and time.monotonic() < stop_deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    hotkey_before_stop_completed = controller.holdVoiceHotkeyText
    dialog_visible_before_stop_completed = bool(
        shortcut_dialog is not None and shortcut_dialog.property("visible")
    )
    pending_before_stop_completed = (
        str(shortcut_dialog.property("pendingChord"))
        if shortcut_dialog is not None else ""
    )
    blocking_capture.allow_stop.set()
    deadline = time.monotonic() + 5.0
    while (controller.hotkeyCaptureActive or controller.voiceHotkeyBusy) \
            and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    dialog_visible_after_stop_completed = bool(
        shortcut_dialog is not None and shortcut_dialog.property("visible")
    )
saved_config = m.config.load_config(m.config.config_path(m.config.config_root()))
voice_save_status = controller.statusMessage
status_bar = (
    root_objects[0].findChild(QObject, "globalStatusBar") if root_objects else None
)
tab_bar.setProperty("currentIndex", 0)
app.processEvents()
voice_feedback_on_device = bool(status_bar.property("hasStatus"))
tab_bar.setProperty("currentIndex", 2)
app.processEvents()
voice_feedback_on_voice = bool(status_bar.property("hasStatus"))
tab_bar.setProperty("currentIndex", 1)
model.setActionTextAt(model.index_of("power"), "escape")
app.processEvents()
mapping_dirty_on_buttons = bool(status_bar.property("hasStatus"))
tab_bar.setProperty("currentIndex", 2)
app.processEvents()
mapping_dirty_on_voice = bool(status_bar.property("hasStatus"))
root_window = root_objects[0]
maximize_button = root_window.findChild(QObject, "maximizeWindowButton")
assert maximize_button is not None
assert QMetaObject.invokeMethod(maximize_button, "clicked")
app.processEvents()
maximized_by_button = maximize_button.property("kind") == "restore"
assert QMetaObject.invokeMethod(maximize_button, "clicked")
app.processEvents()
restored_by_button = maximize_button.property("kind") == "maximize"
root_window.hide()
app.processEvents()
hidden_before_restore = not bool(root_window.property("visible"))
controller.windowRestoreRequested.emit()
app.processEvents()
restored_by_request = bool(root_window.property("visible"))
root_window.close()
app.processEvents()
hidden_after_second_close = not bool(root_window.property("visible"))
result = {
    "root_count": len(root_objects),
    "warnings": [w.toString() for w in warnings],
    "title": root_objects[0].property("title") if root_objects else None,
    "width": root_objects[0].property("width") if root_objects else None,
    "height": root_objects[0].property("height") if root_objects else None,
    "initial_settings_dirty": initial_settings_dirty,
    "retired_finish_tap_control_exists": bool(
        root_objects
        and root_objects[0].findChild(QObject, "voiceReleaseFinishTapSwitch")
    ),
    "voice_hotkey_recording": (
        voice_page.property("voiceHotkeyRecording")
        if voice_page is not None else None
    ),
    "hotkey_before_capture": hotkey_before_capture,
    "hotkey_before_stop_completed": hotkey_before_stop_completed,
    "dialog_opened": dialog_opened,
    "dialog_visible_before_stop_completed": dialog_visible_before_stop_completed,
    "pending_before_stop_completed": pending_before_stop_completed,
    "dialog_visible_after_stop_completed": dialog_visible_after_stop_completed,
    "saved_voice_hotkey": saved_config.get("voice_slot_hotkeys", {}).get("1"),
    "voice_save_status": voice_save_status,
    "voice_feedback_on_device": voice_feedback_on_device,
    "voice_feedback_on_voice": voice_feedback_on_voice,
    "mapping_dirty_on_buttons": mapping_dirty_on_buttons,
    "mapping_dirty_on_voice": mapping_dirty_on_voice,
    "maximized_by_button": maximized_by_button,
    "restored_by_button": restored_by_button,
    "hidden_before_restore": hidden_before_restore,
    "restored_by_request": restored_by_request,
    "hidden_after_second_close": hidden_after_second_close,
}

# XRBM-035: the real fast-close gate this probe exists to be - calls the
# EXACT SAME production shutdown helper run_settings_window() calls right
# after app.exec() returns (see qt_settings_app.py's module docstring and
# _shutdown_diagnostics_workers()'s own docstring), while every Qt/Python
# object built above (including the DiagnosticsController constructed by
# _load_qt_classes()/DiagnosticsController(...) above, which already
# started a REAL background BLE-discovery worker thread in its own
# __init__ - never faked/skipped here) is still fully alive. This is what
# actually reproduces the real settings-window-closes-quickly race, and
# actually exercises the fix for it.
controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print("STAGE:shutdown", file=sys.stderr, flush=True)

print(json.dumps(result))
"""


_PRIVATE_ABOUT_DIALOG_PROBE_SCRIPT = r"""
import json
import os
from time import monotonic

from PySide6.QtCore import QMetaObject, QPointF, Qt
from PySide6.QtTest import QTest
from motedeck import qt_settings_app as m
from motedeck import private_profile
from unittest import mock
import socket
import urllib.request

private_profile.activate()
network_guard = mock.patch.object(socket, "create_connection", side_effect=AssertionError("unexpected network"))
download_guard = mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("unexpected download"))
connect = network_guard.start()
download = download_guard.start()
m.audio_output.enumerate_output_endpoints = lambda: []


def find_child(root, name, visited=None):
    # QObject and visual child edges overlap. Visit each object only once
    # per lookup, rather than repeatedly traversing shared QML subtrees.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = find_child(child, name, visited)
        if found is not None:
            return found
    return None


def render(window, app, count=12):
    for _ in range(count):
        window.grabWindow()
        app.processEvents()
        QTest.qWait(5)


def item_geometry(item):
    assert item is not None
    origin = item.mapToScene(QPointF(0, 0))
    width = float(item.property("width"))
    height = float(item.property("height"))
    return {
        "visible": bool(item.property("visible")),
        "x": float(origin.x()),
        "y": float(origin.y()),
        "width": width,
        "height": height,
        "right": float(origin.x()) + width,
        "bottom": float(origin.y()) + height,
    }


def popup_geometry(popup):
    x = float(popup.property("x"))
    y = float(popup.property("y"))
    width = float(popup.property("width"))
    height = float(popup.property("height"))
    return {
        "visible": bool(popup.property("visible")),
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "right": x + width,
        "bottom": y + height,
    }


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle("FluentWinUI3")
app = QGuiApplication.instance() or QGuiApplication([])
m.single_instance.bridge_instance_running = lambda: False
m.hid_elevation_windows.inspect_installed_helper = lambda: (
    m.hid_elevation_windows.HidHelperState(True, "ready")
)
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(
    controller, m.config.config_root(), auto_refresh=False
)
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
warnings = []
engine.warnings.connect(lambda values: warnings.extend(values))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
window.setWidth(int(os.environ["PROBE_WIDTH"]))
window.setHeight(int(os.environ["PROBE_HEIGHT"]))
window.show()
render(window, app)

for forbidden in ("checkApplicationUpdateButton", "applicationUpdateDialog",
                  "startupUpdateTimer", "rescueDialog", "rescueInstallButton"):
    assert find_child(window, forbidden) is None, forbidden
hero = find_child(window, "currentDeviceRow")
assert hero is not None
hero_geometry = item_geometry(hero)
assert str(hero.property("stateText")) != ""
assert str(hero.property("descriptionText")) == controller.activeRemoteLabel
hero_buttons = [item_geometry(find_child(window, name)) for name in (
    "refreshDeviceChecksButton", "openBluetoothSettingsButton", "selectRemoteButton",
)]
for button in hero_buttons:
    assert button["visible"]
    assert hero_geometry["x"] <= button["x"]
    assert button["right"] <= hero_geometry["right"] + 0.5
for first, second in zip(hero_buttons, hero_buttons[1:]):
    assert first["right"] <= second["x"] + 0.5

controller._config["remote_selection"] = {
    "schema": 1, "active": "a" * 64,
    "devices": [{"key": "a" * 64, "profile": "xiaomi-rc003"}],
}
controller.remoteSelectionChanged.emit()
from unittest import mock
setup_dialog = find_child(window, "quickSetupDialog")
assert setup_dialog is not None
with mock.patch.object(controller, "_detect_vb_cable_installed", return_value=True):
    QMetaObject.invokeMethod(setup_dialog, "open", Qt.DirectConnection)
    for _ in range(60):
        render(window, app, 1)
        if setup_dialog.property("opened"):
            break
assert setup_dialog.property("opened")
wetype_row = find_child(window, "quickSetupRow_0")
assert wetype_row is not None
setup_dialog.setProperty("expandedIndex", 0)
render(window, app)
start_check = find_child(wetype_row, "wetypeVoiceCheckStart")
confirm_check = find_child(wetype_row, "wetypeVoiceCheckConfirm")
assert start_check.property("visible") and not confirm_check.property("visible")
controller._voice_setup_verification.state = "audio_delivered"
controller.voiceSetupVerificationChanged.emit()
render(window, app, 3)
assert confirm_check.property("visible")
QMetaObject.invokeMethod(setup_dialog, "close", Qt.DirectConnection)
for _ in range(60):
    render(window, app, 1)
    if not setup_dialog.property("visible"):
        break
assert controller.voiceSetupVerificationState == "idle"

settings_button = find_child(window, "settingsTabButton")
assert settings_button is not None
point = settings_button.mapToScene(QPointF(settings_button.width() / 2, settings_button.height() / 2)).toPoint()
QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
render(window, app, 3)
assert settings_button.property("checked")
usage_link = find_child(window, "deviceUsageLink")
log_button = find_child(window, "deviceOpenLogButton")
location_link = find_child(window, "deviceLogLocationLink")
assert all(item is not None for item in (log_button, usage_link, location_link))
log_button.forceActiveFocus(Qt.TabFocusReason)
QTest.keyClick(window, Qt.Key_Tab)
render(window, app, 3)
tab_forward = bool(find_child(window, "diagnosticTraceSwitch").property("activeFocus"))
QTest.keyClick(window, Qt.Key_Backtab)
render(window, app, 3)
tab_backward = bool(log_button.property("activeFocus"))
QTest.keyClick(window, Qt.Key_Backtab)
render(window, app, 3)
assert location_link.property("activeFocus")
from unittest import mock

def click_item(item):
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    render(window, app, 3)

summary_button = find_child(window, "voiceDiagnosticSummaryButton")
assert summary_button is not None and summary_button.property("visible")
click_item(summary_button)
summary_dialog = find_child(window, "voiceDiagnosticSummaryDialog")
assert summary_dialog.property("visible"), "diagnostic summary did not open"
summary_preview = find_child(window, "voiceDiagnosticSummaryPreview")
assert summary_preview.property("text") == controller.voiceDiagnosticSummary()
click_item(find_child(window, "copyVoiceDiagnosticSummaryButton"))
assert app.clipboard().text() == summary_preview.property("text")
for _ in range(60):
    render(window, app, 1)
    if not summary_dialog.property("visible"):
        break
assert not summary_dialog.property("visible")

about_dialog = find_child(window, "aboutDialog")
assert about_dialog is not None
usage_link.forceActiveFocus(Qt.TabFocusReason)
click_item(usage_link)
assert about_dialog.property("visible"), "about dialog did not open"
about_geometry = popup_geometry(about_dialog)
assert find_child(window, "aboutVersionLabel").property("text")
assert find_child(window, "closeAboutDialogButton").property("visible")
target = m.WEBSITE_URL
with mock.patch.object(m.shell_targets, "open_external_target", return_value=
        m.shell_targets.ExternalTargetResult(m.shell_targets.ExternalTargetOutcome.OPENED, target)) as opener:
    click_item(find_child(window, "aboutWebsiteLink"))
    opener.assert_called_once_with(target)
QMetaObject.invokeMethod(about_dialog, "close", Qt.DirectConnection)
for _ in range(60):
    render(window, app, 1)
    if not about_dialog.property("visible"):
        break
assert not about_dialog.property("visible"), "about dialog did not close"
# SettingsDialog does not own focus restoration for the About link. Check
# the retained real log dialog path below instead of asserting new behavior.
focus_restored = False

log_dialog = find_child(window, "logExportDialog")
assert log_dialog is not None
# Keep this isolated GUI check off the actual Windows desktop/native save dialog.
option_property = log_dialog.metaObject().property(log_dialog.metaObject().indexOfProperty("options"))
non_native_option, valid_option = option_property.enumerator().keyToValue("DontUseNativeDialog")
assert valid_option
log_dialog.setProperty("options", non_native_option)
from PySide6.QtCore import QStandardPaths
QStandardPaths.writableLocation = staticmethod(lambda _location: str(m.config.config_root()))
m.log_export.default_filename = lambda: "日志导出测试.zip"
destination = m.config.config_root() / "日志导出测试.zip"
destination.parent.mkdir(parents=True, exist_ok=True)
for enabled in (False, True):
    controller._diagnostic_trace_enabled = enabled
    controller.desktopBehaviorChanged.emit()
    render(window, app, 3)
    assert log_button.property("enabled")
    click_item(log_button)
    assert log_dialog.property("visible")
    if not enabled:
        QMetaObject.invokeMethod(log_dialog, "reject", Qt.DirectConnection)
        render(window, app, 3)
        focus_restored = bool(log_button.property("activeFocus"))
        click_item(log_button)
    if enabled:
        log_directory = destination.parent / "logs"
        log_directory.mkdir()
        for name in ("app.log", "hid-helper.log", "diagnostic-trace.jsonl"):
            (log_directory / name).write_bytes(b'event\n')
    QMetaObject.invokeMethod(log_dialog, "accept", Qt.DirectConnection)
    deadline = monotonic() + 5
    while controller.logExportBusy and monotonic() < deadline:
        QTest.qWait(10)
    assert not controller.logExportBusy, "log export did not complete within 5 seconds"
    if enabled:
        import zipfile
        assert "已导出 3 个" in controller.statusMessage
        assert destination.exists(), controller.statusMessage
        with zipfile.ZipFile(destination) as archive:
            assert archive.read("hid-helper.log") == b'event\n'
            assert archive.testzip() is None
    else:
        assert "暂无可导出" in controller.statusMessage
    # Exercise the real QML click/controller/location helper, replacing only
    # Explorer so this isolated test never opens a desktop window.
    with mock.patch.object(m.logging_setup.os, "startfile", create=True) as opener:
        click_item(location_link)
        if enabled:
            opener.assert_called_once_with(str(log_directory))
            assert "已打开日志文件夹" in controller.statusMessage
        else:
            opener.assert_not_called()
            assert "日志文件夹尚未生成" in controller.statusMessage

controller._diagnostic_trace_enabled = False
controller._log_export_busy = True
controller.desktopBehaviorChanged.emit()
controller.logExportBusyChanged.emit()
render(window, app, 3)
assert location_link.property("enabled") and not log_button.property("enabled")
with mock.patch.object(m.logging_setup.os, "startfile", create=True) as opener:
    click_item(location_link)
    opener.assert_called_once_with(str(log_directory))
controller._log_export_busy = False
controller.logExportBusyChanged.emit()

link_colors = {
    link.property("textColor").name()
    for link in (usage_link, log_button, location_link)
}
assert len(link_colors) == 1
for link in (usage_link, log_button, location_link):
    # v2 稿 .btn-t：透明底、无下划线
    assert link.property("flat")
    assert not link.property("font").underline()
for link, row_name in (
    (usage_link, "runtimeLogRow"),
    (location_link, "diagnosticTraceRow"),
    (log_button, "diagnosticTraceRow"),
):
    row = item_geometry(find_child(window, row_name))
    link_geometry = item_geometry(link)
    assert row["x"] <= link_geometry["x"]
    assert link_geometry["right"] <= row["right"] + 0.5
if os.environ.get("PROBE_SCREENSHOT_DIR"):
    window.grabWindow().save(os.path.join(os.environ["PROBE_SCREENSHOT_DIR"], "device-links.png"))
connect.assert_not_called()
download.assert_not_called()
assert m.config.config_root() == __import__("pathlib").Path(os.environ["LOCALAPPDATA"]) / "ClickPilot"
result = {
    "warnings": [warning.toString() for warning in warnings],
    "window": {
        "width": float(window.property("width")),
        "height": float(window.property("height")),
    },
    "tab_forward": tab_forward,
    "tab_backward": tab_backward,
    "focus_restored": focus_restored,
    "about_geometry": about_geometry,
}
assert controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
network_guard.stop()
download_guard.stop()
print(json.dumps(result, ensure_ascii=False))
"""


_RC003_ONLY_DEVICE_PAGE_PROBE_SCRIPT = r"""
import json
import os
from types import SimpleNamespace

from PySide6.QtCore import QPointF
from motedeck import qt_settings_app as m


def find_child(root, name, visited=None):
    # QObject and visual child edges overlap. Visit each object only once
    # per lookup, rather than repeatedly traversing shared QML subtrees.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = find_child(child, name, visited)
        if found is not None:
            return found
    return None


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle(os.environ.get("PROBE_STYLE", "Basic"))
app = QGuiApplication.instance() or QGuiApplication([])
m.single_instance.bridge_instance_running = lambda: False
m.hid_elevation_windows.inspect_installed_helper = lambda: (
    m.hid_elevation_windows.HidHelperState(True, "ready")
)
model = ButtonMappingModel()
controller = SettingsController(model)
controller._config = dict(controller._config, remote_selection={
    "schema": 1,
    "devices": [{"key": "a" * 64, "profile": "xiaomi-rc003"}],
    "active": "a" * 64,
})
diagnostics_controller = DiagnosticsController(
    controller,
    m.config.config_root(),
    auto_refresh=False,
)
# Runtime status cases provide their own deterministic diagnostic rows.
# Prevent the real post-connect refresh from racing and replacing those rows.
diagnostics_controller.refreshDiagnostics = lambda: None
diagnostics_controller._check_rows = [
    {
        "checkId": "probe_seed",
        "status": "pass",
        "detail": "",
        "resultCode": "ready",
    }
]
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
window.setProperty("initialDiagnosticsStarted", True)
window.setWidth(640)
window.setHeight(480)
window.show()
tab_bar = find_child(window, "tabBar")
assert tab_bar is not None
tab_bar.setProperty("currentIndex", 1)
for _ in range(10):
    window.grabWindow()
    app.processEvents()

rc003_layout = find_child(window, "rc003MappingLayout")
assert rc003_layout is not None
result = {
    "rc003_visible": bool(rc003_layout.property("visible")),
    "mapping_page_title": controller.mappingPageTitle,
    "device_options": list(controller.deviceOptions),
}
tab_bar.setProperty("currentIndex", 0)
for _ in range(10):
    window.grabWindow()
    app.processEvents()
result["device_rows"] = all(
    find_child(window, name) is not None
    for name in (
        "currentDeviceRow",
        "buttonReceiverRow",
        "remoteServiceRow",
    )
)

for timer_name in ("bridgeStatusRefreshTimer", "bridgeLaunchPollTimer"):
    timer = find_child(window, timer_name)
    if timer is not None:
        timer.setProperty("running", False)

current_device_row = find_child(window, "currentDeviceRow")
button_receiver_row = find_child(window, "buttonReceiverRow")
remote_service_row = find_child(window, "remoteServiceRow")
assert current_device_row is not None
assert button_receiver_row is not None
assert remote_service_row is not None


def settle():
    for _ in range(4):
        window.grabWindow()
        app.processEvents()


def column_snapshot(name):
    item = find_child(window, name)
    assert item is not None, name
    origin = item.mapToScene(QPointF(0, 0))
    return {
        "x": float(origin.x()),
        "y": float(origin.y()),
        "bottom": float(origin.y() + item.property("height")),
        "width": float(item.property("width")),
    }


def row_snapshot(row, description_name=""):
    color = row.property("stateColor")
    return {
        "state": str(row.property("stateText")),
        "detail": str(row.property("descriptionText")),
        "color": color.name() if hasattr(color, "name") else str(color),
    }


result["device_tiles"] = [
    column_snapshot(name)
    for name in ("buttonReceiverRow", "remoteServiceRow")
]


def runtime_case(
    raw_state,
    tap_state,
    *,
    voice_state="ready",
    connected=False,
    restart=False,
    reconnect=False,
    ble_code="ready",
    connection_state=None,
):
    diagnostics_controller._is_refreshing = False
    diagnostics_controller._check_rows = [
        {
            "checkId": "ble_candidate",
            "status": "pass" if ble_code == "ready" else "fail",
            "detail": "文案变化也不能改变状态",
            "resultCode": ble_code,
        }
    ]
    diagnostics_controller.isRefreshingChanged.emit()
    diagnostics_controller.checkResultsChanged.emit()
    controller._set_bridge_running(True)
    controller._set_bridge_launch_phase("waiting")
    controller._set_bridge_reconnect_busy(False)
    controller._set_bridge_reconnect_available(reconnect)
    controller._set_bridge_restart_recommended(restart)
    controller._set_bridge_connected(connected)
    controller._set_bridge_connection_state(
        connection_state
        if connection_state is not None
        else "connected"
        if connected
        else "waiting_for_device"
    )
    controller._set_bridge_input_states(
        SimpleNamespace(
            raw_input_state=raw_state,
            hid_tap_state=tap_state,
            voice_key_physicalizer_state=voice_state,
        )
    )
    settle()
    action = find_child(window, "bridgeActionButton")
    return {
        "device": row_snapshot(current_device_row),
        "buttons": row_snapshot(button_receiver_row),
        "service": row_snapshot(remote_service_row),
        "action": {
            "visible": bool(action.property("visible")),
            "text": str(action.property("text")),
        },
    }


def diagnostics_case(*, ble_status, ble_code, raw_code):
    controller._set_bridge_running(False)
    controller._set_bridge_connected(False)
    controller._set_bridge_connection_state("stopped")
    controller._set_bridge_restart_recommended(False)
    controller._set_bridge_input_states(None)
    controller._set_bridge_launch_phase("idle")
    diagnostics_controller._is_refreshing = False
    diagnostics_controller._check_rows = [
        {
            "checkId": "os_version",
            "status": "pass",
            "detail": "irrelevant",
            "resultCode": "ready",
        },
        {
            "checkId": "ble_candidate",
            "status": ble_status,
            "detail": "文案变化也不能改变状态",
            "resultCode": ble_code,
        },
        {
            "checkId": "raw_input",
            "status": "fail",
            "detail": "文案变化也不能改变状态",
            "resultCode": raw_code,
        },
    ]
    diagnostics_controller.isRefreshingChanged.emit()
    diagnostics_controller.checkResultsChanged.emit()
    settle()
    action = find_child(window, "bridgeActionButton")
    return {
        "device": row_snapshot(current_device_row),
        "buttons": row_snapshot(button_receiver_row),
        "service": row_snapshot(remote_service_row),
        "action": {
            "visible": bool(action.property("visible")),
            "text": str(action.property("text")),
        },
    }


result["status_cases"] = {
    "partial_raw_ready": runtime_case("ready", "failed", connected=True),
    "shared_host": runtime_case("ready", "selected_device_shared_host", connected=True),
    "conflict": runtime_case(
        "ambiguous", "waiting_for_rc003_host", reconnect=True
    ),
    "asleep": runtime_case(
        "no_device", "waiting_for_rc003_host", reconnect=True
    ),
    "unpaired_running": runtime_case(
        "no_device",
        "waiting_for_rc003_host",
        reconnect=True,
        ble_code="no_candidate",
    ),
    "connected_input_wait": runtime_case(
        "no_device", "waiting_for_rc003_host", connected=True
    ),
    "armed_before_first_report": runtime_case(
        "ready", "attached_waiting_for_hid_io", connected=True
    ),
    "first_hid_input_wait": runtime_case(
        "no_device", "attached_waiting_for_hid_io", reconnect=True
    ),
    "first_hid_input_wait_connected": runtime_case(
        "device_removed", "attached_waiting_for_hid_io", connected=True
    ),
    "verified_hid_without_raw": runtime_case(
        "no_device", "ready", reconnect=True
    ),
    "restart": runtime_case("ready", "ready", connected=True, restart=True),
    "reconnect": runtime_case(
        "ready", "ready", connected=False, reconnect=True
    ),
    "retry_wait": runtime_case(
        "ready",
        "ready",
        connected=False,
        reconnect=True,
        connection_state="retry_wait",
    ),
    "connecting": runtime_case(
        "ready",
        "ready",
        connected=False,
        reconnect=True,
        connection_state="connecting",
    ),
    "voice_recovering": runtime_case(
        "ready", "ready", voice_state="recovering", connected=True
    ),
    "hid_recovering": runtime_case("ready", "recovering", connected=True),
    "voice_failed": runtime_case(
        "ready",
        "ready",
        voice_state="failed",
        connected=True,
        restart=True,
    ),
    "raw_ready_hid_wait": runtime_case(
        "ready", "waiting_for_rc003_host", connected=True, reconnect=True
    ),
    "raw_failed_hid_wait": runtime_case(
        "failed", "waiting_for_rc003_host", reconnect=True
    ),
    "unknown": runtime_case("unknown", "unknown", voice_state="unknown"),
    "raw_failure": diagnostics_case(
        ble_status="pass",
        ble_code="ready",
        raw_code="probe_failed",
    ),
    "raw_asleep": diagnostics_case(
        ble_status="pass",
        ble_code="ready",
        raw_code="no_device",
    ),
    "raw_unpaired": diagnostics_case(
        ble_status="fail",
        ble_code="no_candidate",
        raw_code="no_device",
    ),
}
tab_bar.setProperty("currentIndex", 2)
for _ in range(10):
    window.grabWindow()
    app.processEvents()
result["voice_sections"] = all(
    find_child(window, name) is not None
    for name in (
        "audioPrerequisiteSection",
        "voiceKeySection",
        "voiceProfileSection",
    )
)

controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps(result))
"""


_SETTINGS_SHELL_LAYOUT_PROBE_SCRIPT = r"""
import json
import os

from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest
from motedeck import qt_settings_app as m


def find_child(root, name, visited=None):
    # QObject and visual child edges overlap. Visit each object only once
    # per lookup, rather than repeatedly traversing shared QML subtrees.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = find_child(child, name, visited)
        if found is not None:
            return found
    return None


def render(window, app):
    for _ in range(12):
        window.grabWindow()
        app.processEvents()


def bounds(window, name):
    item = find_child(window, name)
    assert item is not None, name + " missing"
    origin = item.mapToScene(QPointF(0, 0))
    width = float(item.property("width"))
    height = float(item.property("height"))
    return {
        "visible": bool(item.property("visible")),
        "x": float(origin.x()),
        "y": float(origin.y()),
        "width": width,
        "height": height,
        "right": float(origin.x()) + width,
        "bottom": float(origin.y()) + height,
    }


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle(os.environ.get("PROBE_STYLE", "Basic"))
app = QGuiApplication.instance() or QGuiApplication([])
bridge_state = {"running": False}
m.single_instance.bridge_instance_running = lambda: bridge_state["running"]
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(controller, m.config.config_root())
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
warnings = []
engine.warnings.connect(lambda values: warnings.extend(values))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
window.setWidth(int(os.environ["PROBE_WIDTH"]))
window.setHeight(int(os.environ["PROBE_HEIGHT"]))
window.show()
render(window, app)

tab_bar = find_child(window, "tabBar")
assert tab_bar is not None
status_bar = find_child(window, "globalStatusBar")
status_text = find_child(window, "globalStatusText")
assert status_bar is not None and status_text is not None

result = {
    "warnings": [],
    "width": int(window.property("width")),
    "height": int(window.property("height")),
    "initial_status_visible": bool(status_bar.property("visible")),
    "initial_status_has_status": bool(status_bar.property("hasStatus")),
    "initial_status_text_visible": bool(status_text.property("visible")),
    "initial_status_text": str(status_text.property("text")),
    "navigation": {
        name: bounds(window, name)
        for name in (
            "navigationBar",
            "connectionTabButton",
            "mappingTabButton",
            "permissionsTabButton",
            "diagnosticsTabButton",
        )
    },
}

tab_bar.setProperty("currentIndex", 0)
render(window, app)
connection_names = (
    "connectionPageContent",
    "deviceSection",
    "deviceCombo",
    "rc003OutputSection",
    "endpointCombo",
    "bridgeSection",
    "bridgeNotRunningWarning",
    "connectionActionRow",
    "restoreDefaultsButton",
    "deviceSaveButton",
    "saveAndLaunchButton",
)
connection_scroll = find_child(window, "connectionScroll")
result["connection"] = {
    "items": {name: bounds(window, name) for name in connection_names},
    "content_width": float(connection_scroll.property("contentWidth")),
    "available_width": float(connection_scroll.property("availableWidth")),
    "launch_status": str(find_child(window, "launchStatusText").property("text")),
    "bridge_warning": str(find_child(window, "bridgeNotRunningWarning").property("text")),
    "save_highlighted": bool(find_child(window, "deviceSaveButton").property("highlighted")),
    "launch_highlighted": bool(find_child(window, "saveAndLaunchButton").property("highlighted")),
}

controller._bridge_launch_elapsed_seconds = 12
controller.bridgeLaunchElapsedSecondsChanged.emit()
controller._set_bridge_launch_phase("waiting")
render(window, app)
result["connection"]["waiting_progress"] = {
    "visible": bool(find_child(window, "bridgeLaunchProgress").property("visible")),
    "indicator_running": bool(
        find_child(window, "bridgeLaunchBusyIndicator").property("running")
    ),
    "stage_text": str(find_child(window, "bridgeLaunchStageText").property("text")),
    "elapsed_visible": bool(
        find_child(window, "bridgeLaunchElapsedText").property("visible")
    ),
    "elapsed_text": str(find_child(window, "bridgeLaunchElapsedText").property("text")),
}

controller._set_bridge_launch_phase("connected")
render(window, app)
result["connection"]["connected_progress"] = {
    "visible": bool(find_child(window, "bridgeLaunchProgress").property("visible")),
    "indicator_running": bool(
        find_child(window, "bridgeLaunchBusyIndicator").property("running")
    ),
    "stage_text": str(find_child(window, "bridgeLaunchStageText").property("text")),
}

controller._set_launch_status("AUDIT_LAUNCH_RESULT_MUST_BE_VISIBLE")
render(window, app)
result["connection"]["explicit_launch_status"] = str(
    find_child(window, "launchStatusText").property("text")
)

bridge_timer = find_child(window, "bridgeStatusRefreshTimer")
assert bridge_timer is not None
bridge_state["running"] = True
controller.refreshBridgeState()
render(window, app)
result["connection"]["warning_after_external_start"] = str(
    find_child(window, "bridgeNotRunningWarning").property("text")
)
bridge_state["running"] = False
controller.refreshBridgeState()
render(window, app)
result["connection"]["warning_after_external_exit"] = str(
    find_child(window, "bridgeNotRunningWarning").property("text")
)

tab_bar.setProperty("currentIndex", 1)
render(window, app)
mapping_names = (
    "rc003MappingLayout",
    "mappingActionsPanel",
    "mappingList",
    "mappingLines",
    "activeMappingLine",
    "leftMappingCards",
    "photoSidebar",
    "rightMappingCards",
        "mappingListFrame",
        "detectRealKeyButton",
        "restoreMappingDefaultsButton",
        "editMapping_power",
        "editMapping_tv",
)
result["mapping"] = {
    "items": {name: bounds(window, name) for name in mapping_names},
}

tab_bar.setProperty("currentIndex", 2)
render(window, app)
permissions_names = (
    "permissionsPageContent",
    "requiredPermissionsSection",
    "openBluetoothSettingsButton",
    "openMicrophonePrivacyButton",
    "openSoundInputSettingsButton",
)
permissions_scroll = find_child(window, "permissionsScroll")
result["permissions"] = {
    "items": {name: bounds(window, name) for name in permissions_names},
    "content_width": float(permissions_scroll.property("contentWidth")),
    "available_width": float(permissions_scroll.property("availableWidth")),
}

tab_bar.setProperty("currentIndex", 3)
render(window, app)
diagnostics_names = (
    "diagnosticsPageContent",
    "refreshButton",
    "optionalDriverSection",
    "optionalDriverDescription",
    "selectCableInputButton",
    "launchDriverSetupButton",
    "vbCableChannelTestSection",
    "vbCableChannelDescription",
    "testVbCableChannelButton",
    "diagnosticsFooterSection",
    "diagnosticsFooterDescription",
    "openSpeechSettingsButton",
    "diagnosticsOpenLogButton",
)
diagnostics_scroll = find_child(window, "diagnosticsScroll")
result["diagnostics"] = {
    "items": {name: bounds(window, name) for name in diagnostics_names},
    "content_width": float(diagnostics_scroll.property("contentWidth")),
    "available_width": float(diagnostics_scroll.property("availableWidth")),
    "content_height": float(diagnostics_scroll.property("contentHeight")),
    "available_height": float(diagnostics_scroll.property("availableHeight")),
}

diagnostics_controller._check_rows = [
    {
        "checkId": "audit_refresh",
        "title": "刷新测试",
        "group": "ordinary_buttons",
        "status": "pass",
        "detail": "AUDIT_DETAIL_FIRST",
    }
]
diagnostics_controller.checkResultsChanged.emit()
render(window, app)
diagnostic_result = find_child(window, "diagnosticResult_audit_refresh")
assert diagnostic_result is not None
result["diagnostics"]["detail_before_refresh"] = str(
    diagnostic_result.property("detailText")
)

diagnostics_controller._check_rows = [
    {
        "checkId": "audit_refresh",
        "title": "刷新测试",
        "group": "ordinary_buttons",
        "status": "fail",
        "detail": "AUDIT_DETAIL_AFTER_REFRESH",
    }
]
diagnostics_controller.checkResultsChanged.emit()
render(window, app)
diagnostic_result = find_child(window, "diagnosticResult_audit_refresh")
assert diagnostic_result is not None
result["diagnostics"]["detail_after_refresh"] = str(
    diagnostic_result.property("detailText")
)

controller._set_status_message("neutral status")
render(window, app)
result["neutral_status"] = {
    "visible": bool(status_bar.property("visible")),
    "text": str(status_text.property("text")),
}
controller._set_error_message("priority error")
render(window, app)
result["error_status"] = {
    "visible": bool(status_bar.property("visible")),
    "text": str(status_text.property("text")),
}
result["warnings"] = [warning.toString() for warning in warnings]

controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps(result))
"""


_TAB_FOCUS_SCROLL_PROBE_SCRIPT = r"""
import json

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from motedeck import qt_settings_app as m


def find_child(root, name, visited=None):
    # QObject and visual child edges overlap. Visit each object only once
    # per lookup, rather than repeatedly traversing shared QML subtrees.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = find_child(child, name, visited)
        if found is not None:
            return found
    return None


def render(window, app):
    for _ in range(10):
        window.grabWindow()
        app.processEvents()


def tab_to(window, app, target, limit=20):
    for _ in range(limit):
        if bool(target.property("activeFocus")):
            return True
        QTest.keyClick(window, Qt.Key_Tab)
        render(window, app)
    return bool(target.property("activeFocus"))


def navigation_has_focus(window):
    return any(
        bool(find_child(window, name).property("activeFocus"))
        for name in (
            "connectionTabButton",
            "mappingTabButton",
            "permissionsTabButton",
            "diagnosticsTabButton",
        )
    )


def visible_in_window(item, window):
    origin = item.mapToScene(QPointF(0, 0))
    return (
        origin.y() >= 0
        and origin.y() + float(item.property("height")) <= float(window.property("height"))
    )


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle("Basic")
app = QGuiApplication.instance() or QGuiApplication([])
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(controller, m.config.config_root())
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
warnings = []
engine.warnings.connect(lambda values: warnings.extend(values))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
window.setWidth(640)
window.setHeight(480)
window.show()
render(window, app)

tab_bar = find_child(window, "tabBar")
tab_bar.setProperty("currentIndex", 0)
render(window, app)
connection_scroll = find_child(window, "connectionScroll")
connection_flickable = connection_scroll.property("contentItem")
connection_flickable.setProperty("contentY", 0)
endpoint = find_child(window, "endpointCombo")
launch = find_child(window, "saveAndLaunchButton")
endpoint.forceActiveFocus(Qt.TabFocusReason)
render(window, app)
connection_reached = tab_to(window, app, launch)
QTest.keyClick(window, Qt.Key_Tab)
render(window, app)
connection_escaped = not bool(launch.property("activeFocus")) and navigation_has_focus(window)

tab_bar.setProperty("currentIndex", 2)
render(window, app)
permissions_scroll = find_child(window, "permissionsScroll")
permissions_flickable = permissions_scroll.property("contentItem")
permissions_flickable.setProperty("contentY", 0)
microphone = find_child(window, "openMicrophonePrivacyButton")
sound_button = find_child(window, "openSoundInputSettingsButton")
microphone.forceActiveFocus(Qt.TabFocusReason)
render(window, app)
permissions_reached = tab_to(window, app, sound_button)
QTest.keyClick(window, Qt.Key_Tab)
render(window, app)
permissions_escaped = not bool(sound_button.property("activeFocus")) and navigation_has_focus(window)

result = {
    "warnings": [warning.toString() for warning in warnings],
    "connection": {
        "reached": connection_reached,
        "escaped": connection_escaped,
        "content_y": float(connection_flickable.property("contentY")),
        "target_visible": visible_in_window(launch, window),
    },
    "permissions": {
        "reached": permissions_reached,
        "escaped": permissions_escaped,
        "content_y": float(permissions_flickable.property("contentY")),
        "target_visible": visible_in_window(sound_button, window),
    },
}
controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps(result))
"""


_SELECTION_COMBO_STATE_PROBE_SCRIPT = r"""
import json

from motedeck import qt_settings_app as m
from PySide6.QtCore import QObject, QMetaObject, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuickControls2 import QQuickStyle

QQuickStyle.setStyle("Basic")
app = QGuiApplication.instance() or QGuiApplication([])
engine = QQmlEngine()
qml_dir = m._qml_directory()
component = QQmlComponent(engine)
component.setData(
    b'''import QtQuick
import QtQuick.Controls
ApplicationWindow {
    visible: true
    width: 480
    height: 280
    SelectionComboBox {
        objectName: "emptyCombo"
        model: []
        currentIndex: -1
        recommendedIndex: -1
    }
    SelectionComboBox {
        objectName: "ordinaryCombo"
        model: ["Speakers"]
        currentIndex: 0
        recommendedIndex: -1
    }
    SelectionComboBox {
        objectName: "recommendedCombo"
        model: ["CABLE Input"]
        currentIndex: 0
        recommendedIndex: 0
    }
    SelectionComboBox {
        id: movingCombo
        objectName: "movingCombo"
        y: 120
        width: 320
        model: ["First", "Second"]
        currentIndex: 0
        recommendedIndex: -1
        property bool firstBoldForProbe: false
        property bool secondBoldForProbe: false
        function openPopupForProbe() {
            popup.open()
        }
        function selectSecondForProbe() {
            currentIndex = 1
        }
        function captureBoldForProbe() {
            const first = popup.contentItem.itemAtIndex(0)
            const second = popup.contentItem.itemAtIndex(1)
            firstBoldForProbe = first ? first.contentItem.font.weight >= Font.DemiBold : false
            secondBoldForProbe = second ? second.contentItem.font.weight >= Font.DemiBold : false
        }
    }
}''',
    QUrl.fromLocalFile(str(qml_dir / "SelectionComboBoxProbe.qml")),
)
assert component.isReady(), [error.toString() for error in component.errors()]
window = component.create()
assert window is not None, [error.toString() for error in component.errors()]
app.processEvents()

result = {}
for key, object_name in (
    ("empty", "emptyCombo"),
    ("ordinary", "ordinaryCombo"),
    ("recommended", "recommendedCombo"),
):
    combo = window.findChild(QObject, object_name)
    assert combo is not None, object_name
    result[key] = combo.property("displayText")

moving = window.findChild(QObject, "movingCombo")
assert moving is not None
assert QMetaObject.invokeMethod(
    moving,
    "openPopupForProbe",
    Qt.ConnectionType.DirectConnection,
)
for _ in range(12):
    app.processEvents()
    window.grabWindow()
assert QMetaObject.invokeMethod(
    moving,
    "captureBoldForProbe",
    Qt.ConnectionType.DirectConnection,
)
result["bold_initial"] = [
    moving.property("firstBoldForProbe"),
    moving.property("secondBoldForProbe"),
]
assert QMetaObject.invokeMethod(
    moving,
    "selectSecondForProbe",
    Qt.ConnectionType.DirectConnection,
)
for _ in range(4):
    app.processEvents()
    window.grabWindow()
assert QMetaObject.invokeMethod(
    moving,
    "captureBoldForProbe",
    Qt.ConnectionType.DirectConnection,
)
result["bold_after_move"] = [
    moving.property("firstBoldForProbe"),
    moving.property("secondBoldForProbe"),
]

print(json.dumps(result, ensure_ascii=False))
"""


_THREE_PAGE_LAYOUT_PROBE_SCRIPT = r"""
import json
import os
from motedeck.mouse_control_qt import MouseControlController

from PySide6.QtCore import QMetaObject, QPointF, Qt
from PySide6.QtTest import QTest
from motedeck import qt_settings_app as m


def find_child(root, name, visited=None):
    # QObject and visual child edges overlap. Visit each object only once
    # per lookup, rather than repeatedly traversing shared QML subtrees.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = find_child(child, name, visited)
        if found is not None:
            return found
    return None


_NAMED_ITEMS = None


def _index_items(root):
    global _NAMED_ITEMS
    names = {}
    visited = set()
    def walk(node):
        if node in visited:
            return
        visited.add(node)
        name = node.objectName()
        if name and name not in names:
            names[name] = node
        children = list(node.children())
        child_items = getattr(node, "childItems", None)
        if callable(child_items):
            children.extend(child for child in child_items() if child not in children)
        for child in children:
            walk(child)
    walk(root)
    _NAMED_ITEMS = names


def lookup(root, name):
    if _NAMED_ITEMS is None:
        _index_items(root)
    return _NAMED_ITEMS.get(name)


def render(window, app, count=10):
    image = None
    for _ in range(count):
        image = window.grabWindow()
        app.processEvents()
    _index_items(window)
    return image


def bounds(window, name):
    item = lookup(window, name)
    assert item is not None, name + " missing"
    map_to_scene = getattr(item, "mapToScene", None)
    if callable(map_to_scene):
        origin = map_to_scene(QPointF(0, 0))
        origin_x = float(origin.x())
        origin_y = float(origin.y())
    else:
        origin_x = float(item.property("x"))
        origin_y = float(item.property("y"))
    width = float(item.property("width"))
    height = float(item.property("height"))
    return {
        "visible": bool(item.property("visible")),
        "x": origin_x,
        "y": origin_y,
        "width": width,
        "height": height,
        "right": origin_x + width,
        "bottom": origin_y + height,
    }


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle(os.environ.get("PROBE_STYLE", "Basic"))
app = QGuiApplication.instance() or QGuiApplication([])
m.single_instance.bridge_instance_running = lambda: False
m.windows_diagnostics.run_diagnostics = lambda **_kwargs: (
    m.windows_diagnostics.DiagnosticsReport(checks=())
)
# Voice-page layout must not depend on which sound devices the machine
# running the probe happens to expose: a bare CI runner has no VB-CABLE, so
# the "pick the recommended endpoint" control would collapse and every
# column assertion below would drift. Pin one deterministic CABLE playback
# endpoint (unique on the preferred host API, so selection cannot be
# ambiguous) before the controller reads the device list.
m.audio_output.enumerate_output_endpoints = lambda: [
    m.audio_output.AudioEndpoint(
        name="CABLE Input (VB-Audio Virtual Cable)", host_api="Windows WASAPI"
    ),
    m.audio_output.AudioEndpoint(
        name="Speakers (High Definition Audio)", host_api="MME"
    ),
]
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(
    controller, m.config.config_root(), auto_refresh=False
)
qmlRegisterSingletonInstance(
    SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller
)
qmlRegisterSingletonInstance(
    ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model
)
qmlRegisterSingletonInstance(
    DiagnosticsController,
    "OvbRc003Settings",
    1,
    0,
    "DiagnosticsController",
    diagnostics_controller,
)

mouse_controller = MouseControlController()
qmlRegisterSingletonInstance(
    MouseControlController, "OvbRc003Settings", 1, 0,
    "MouseControlController", mouse_controller,
)
engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
warnings = []
engine.warnings.connect(lambda values: warnings.extend(values))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
window.setWidth(int(os.environ["PROBE_WIDTH"]))
window.setHeight(int(os.environ["PROBE_HEIGHT"]))
window.show()
render(window, app)

tab_bar = find_child(window, "tabBar")
assert tab_bar is not None
result = {
    "width": float(window.property("width")),
    "height": float(window.property("height")),
    "warnings": [],
    "clientShell": bounds(window, "clientShell"),
    "titleBar": bounds(window, "titleBar"),
    "navigationBar": bounds(window, "navigationBar"),
    "contentArea": bounds(window, "contentArea"),
    "pages": {},
}

mouse_button = lookup(window, "mouseTabButton")
settings_button = lookup(window, "settingsTabButton")
window.requestActivate()
QTest.qWaitForWindowActive(window)
mouse_button.forceActiveFocus(Qt.TabFocusReason)
QTest.keyClick(window, Qt.Key_Tab)
assert settings_button.hasActiveFocus()
QTest.keyClick(window, Qt.Key_Backtab)
assert mouse_button.hasActiveFocus()


def scroll_snapshot(scroll_name, end_item_name):
    scroll = lookup(window, scroll_name)
    assert scroll is not None, scroll_name + " missing"
    flick = scroll if scroll_name == "settingsScroll" else scroll.property("contentItem")
    original_y = flick.property("contentY")
    flick.setProperty(
        "contentY",
        max(0.0, flick.property("contentHeight") - flick.property("height")),
    )
    render(window, app)
    end = bounds(window, end_item_name)
    flick.setProperty("contentY", original_y)
    render(window, app)
    return {
        "box": dict(bounds(window, scroll_name), clip=bool(scroll.property("clip"))),
        "end": end,
    }


def capture_page(index, name, content_name, item_names):
    tab_bar.setProperty("currentIndex", index)
    render(window, app)
    screenshot_dir = os.environ.get("PROBE_SCREENSHOT_DIR")
    if screenshot_dir:
        os.makedirs(screenshot_dir, exist_ok=True)
        render(window, app, 2).save(
            os.path.join(
                screenshot_dir,
                f"{os.environ.get('PROBE_STYLE', 'Basic')}-"
                f"{int(result['width'])}x{int(result['height'])}-{name}.png",
            )
        )
    result["pages"][name] = {
        "content": bounds(window, content_name),
        "items": {item_name: bounds(window, item_name) for item_name in item_names},
    }


capture_page(
    0,
    "device",
    "devicePageContent",
    (
        "devicePageHeader",
        "devicePageTitle",
        "devicePageSubtitle",
        "currentDeviceRow",
        "deviceTiles",
        "buttonReceiverRow",
        "remoteServiceRow",
    ),
)
result["device_tiles"] = [
    bounds(window, name)
    for name in ("buttonReceiverRow", "remoteServiceRow", "deviceMouseControlRow")
]
result["device_tile_statuses"] = [
    bounds(window, name)
    for name in ("buttonReceiverRow_stateLabel", "remoteServiceRow_stateLabel", "deviceMouseControlStatus")
]
result["device_scroll"] = scroll_snapshot("deviceScroll", "deviceTiles")

capture_page(
    1,
    "buttons",
    "rc003MappingLayout",
    (
        "mappingPageHeader",
        "mappingPageTitle",
        "mappingAppsBar",
        "mappingList",
        "photoSidebar",
        "mappingActionsPanel",
    ),
)
controller._set_key_detection_text("检测时请按下遥控器上的按键。")
controller._set_key_detection_active_state(True)
render(window, app)
result["mapping_feedback"] = {
    "slot": bounds(window, "mappingFeedbackSlot"),
    "toolbar": bounds(window, "mappingActionsBar"),
    "detect": bounds(window, "detectRealKeyButton"),
    "import_export": bounds(window, "mappingBundleButton"),
}
controller._set_key_detection_active_state(False)

capture_page(
    2,
    "voice",
    "voicePageContent",
    (
        "voicePageHeader",
        "voicePageTitle",
        "audioPrerequisiteSection",
        "audioPrerequisiteSectionTitle",
        "voiceKeySection",
        "voiceKeySectionTitle",
        "voiceBottomSpacer",
        "voiceLevelRipple",
    ),
)
controller._set_error_message("保存语音设置失败，请确认配置目录可写。", 2)
render(window, app)
wetype_description = lookup(window, "weTypeVoiceHotkeyRow_descriptionLabel")
result["voice_feedback"] = {
    "slot": bounds(window, "voiceFeedbackSlot"),
    "meter": bounds(window, "voiceLevelMeter"),
    "scroll": bounds(window, "voiceScroll"),
    "description": bounds(window, "weTypeVoiceHotkeyRow_descriptionLabel"),
    "description_ink_width": float(wetype_description.property("contentWidth")),
    "switch": bounds(window, "weTypeVoiceHotkeyAutoSwitch"),
}
controller._set_error_message("")
render(window, app)
result["voice_controls"] = {
    name: bounds(window, name)
    for name in (
        "installVirtualAudioButton",
        "endpointCombo",
        "openMicrophonePrivacyButton",
        "manageVoiceKeysButton",
        "voiceCycleShortPressSwitch",
        "testVbCableChannelButton",
    )
}
result["voice_scroll"] = scroll_snapshot("voiceScroll", "voiceBottomSpacer")
assert lookup(window, "externalAppsSection") is None
assert not lookup(window, "vokieIntegrationRow").property("visible")
result["voice_recovery_editor"] = {
    "hidden_button": bounds(window, "recoverBridgeButton"),
}
diagnostics_controller._set_vb_cable_bridge_recovery_needed(True)
render(window, app)
result["voice_recovery_editor"]["visible_button"] = bounds(
    window, "recoverBridgeButton"
)
diagnostics_controller._set_vb_cable_bridge_recovery_needed(False)
render(window, app)

capture_page(
    3,
    "mouse",
    "mousePageContent",
    ("mouseControlTitle", "mouseExecutableField", "mouseInitialField",
     "mouseMaxField", "mouseAccelerationField", "mouseFollowBridgeRow"),
)

capture_page(
    4,
    "settings",
    "settingsPageContent",
    (
        "settingsPageHeader", "settingsPageTitle", "runtimeLogRow",
        "deviceUsageLink", "desktopBehaviorSection", "desktopBehaviorSectionTitle",
        "launchAtLoginRow", "launchBridgeOnAppStartRow", "closeBehaviorRow",
        "softwareAssistSection", "softwareAssistSectionTitle", "diagnosticTraceRow",
        "deviceLogLocationLink", "deviceOpenLogButton", "advancedActionsRow", "vokieIntegrationRow",
    ),
)
result["settings_scroll"] = scroll_snapshot("settingsScroll", "vokieIntegrationRow")
vokie_manage = lookup(window, "manageVokieIntegrationButton")
vokie_manage.forceActiveFocus()
render(window, app)


def click_control(control):
    center = QPointF(control.width() / 2, control.height() / 2)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, control.mapToScene(center).toPoint())
    QTest.qWait(230)
    render(window, app)


click_control(vokie_manage)
vokie_dialog = lookup(window, "vokieIntegrationDialog")
assert vokie_dialog.property("visible")
assert vokie_dialog.property("title") == "Vokie 集成（可选）"
assert controller.activePageIndex == 4
vokie_guide_button = lookup(window, "vokieInstallGuideButton")
vokie_guide = lookup(window, "vokieInstallGuide")
assert not vokie_guide.property("visible")
click_control(vokie_guide_button)
assert vokie_guide.property("visible")
assert "ButtonPoint2Vokie" in vokie_guide.property("text")
controller._vokie_bridge.start = lambda: False
click_control(lookup(window, "vokieConnectButton"))
assert vokie_dialog.property("connectionFailed")
assert controller.feedbackPageIndex == 4
click_control(lookup(window, "closeVokieIntegrationDialogButton"))
assert not vokie_dialog.property("visible")
assert vokie_manage.hasActiveFocus()
controller._set_error_message("")
assert lookup(window, "checkApplicationUpdateButton") is None

mapping_button = lookup(window, "mappingTabButton")
tab_bar.setProperty("currentIndex", 2)
render(window, app, 2)
assert QMetaObject.invokeMethod(
    mapping_button,
    "pressed",
    Qt.ConnectionType.DirectConnection,
)
result["mapping_index_on_press"] = int(tab_bar.property("currentIndex"))
click_control(settings_button)
QTest.qWait(300)
assert tab_bar.property("currentIndex") == 4
assert settings_button.property("checked")
assert bounds(window, "navigationIndicator")["y"] == bounds(window, "settingsTabButton")["y"] + 8
result["navigation_backgrounds"] = {
    name: bounds(window, name)
    for name in (
        "deviceTabButton",
        "deviceTabButton_background",
        "mappingTabButton",
        "mappingTabButton_background",
        "voiceTabButton",
        "voiceTabButton_background",
        "mouseTabButton",
        "mouseTabButton_background",
        "settingsTabButton",
        "settingsTabButton_background",
    )
}

result["warnings"] = [warning.toString() for warning in warnings]
# Let this offscreen subprocess join its mouse worker before it exits.
try:
    assert mouse_controller.shutdown(timeout=5.0), "mouse worker did not stop during probe cleanup"
finally:
    controller.shutdownBackgroundTasks()
    m._shutdown_diagnostics_workers()
print(json.dumps(result))
"""


class SettingsShellSourceContractTests(unittest.TestCase):
    def setUp(self):
        qml_dir = Path(qt_settings_app.__file__).resolve().parent / "qml"
        self.main_qml = (qml_dir / "main.qml").read_text(encoding="utf-8")
        self.device_qml = (qml_dir / "DevicePage.qml").read_text(encoding="utf-8")
        self.voice_qml = (qml_dir / "VoicePage.qml").read_text(encoding="utf-8")
        self.buttons_qml = (qml_dir / "ButtonsPage.qml").read_text(
            encoding="utf-8"
        )
        self.shortcut_recorder_qml = (
            qml_dir / "ShortcutRecorderDialog.qml"
        ).read_text(encoding="utf-8")
        self.section_frame_qml = (qml_dir / "SectionFrame.qml").read_text(
            encoding="utf-8"
        )
        self.form_field_qml = (qml_dir / "FormField.qml").read_text(
            encoding="utf-8"
        )
        self.ui_label_qml = (qml_dir / "UiLabel.qml").read_text(
            encoding="utf-8"
        )
        self.battery_gauge_qml = (qml_dir / "BatteryGauge.qml").read_text(
            encoding="utf-8"
        )
        self.selection_combo_qml = (qml_dir / "SelectionComboBox.qml").read_text(
            encoding="utf-8"
        )
        self.nav_button_qml = (qml_dir / "NavButton.qml").read_text(
            encoding="utf-8"
        )
        self.dialog_close_button_qml = (qml_dir / "DialogCloseButton.qml").read_text(
            encoding="utf-8"
        )
        self.icon_glyph_qml = (qml_dir / "IconGlyph.qml").read_text(
            encoding="utf-8"
        )
        self.inline_settings_row_qml = (qml_dir / "InlineSettingsRow.qml").read_text(
            encoding="utf-8"
        )
        self.mapping_card_qml = (qml_dir / "MappingCard.qml").read_text(
            encoding="utf-8"
        )
        self.mapping_apps_bar_qml = (qml_dir / "MappingAppsBar.qml").read_text(
            encoding="utf-8"
        )
        self.mapping_key_label_qml = (qml_dir / "MappingKeyLabel.qml").read_text(
            encoding="utf-8"
        )
        self.tokens_qml = (qml_dir / "Tokens.qml").read_text(encoding="utf-8")
        self.compact_button_qml = (qml_dir / "CompactButton.qml").read_text(
            encoding="utf-8"
        )
        self.compact_tooltip_qml = (qml_dir / "CompactToolTip.qml").read_text(
            encoding="utf-8"
        )
        self.settings_list_row_qml = (qml_dir / "SettingsListRow.qml").read_text(
            encoding="utf-8"
        )
        self.settings_section_title_qml = (
            qml_dir / "SettingsSectionTitle.qml"
        ).read_text(encoding="utf-8")
        self.diagnostic_result_row_qml = (
            qml_dir / "DiagnosticResultRow.qml"
        ).read_text(encoding="utf-8")

    def test_settings_feedback_has_one_global_owner(self):
        self.assertIn('objectName: "globalStatusBar"', self.main_qml)
        self.assertIn(
            "SettingsController.activePageIndex = currentIndex",
            self.main_qml,
        )

    def test_remote_battery_gauge_is_passive_and_anchored_to_sidebar_bottom(self):
        self.assertIn('objectName: "remoteBatteryGauge"', self.main_qml)
        self.assertIn("anchors.bottom: parent.bottom", self.main_qml)
        self.assertIn(
            "visible: SettingsController.remoteBatteryLevel >= 0", self.main_qml
        )
        self.assertIn("level: SettingsController.remoteBatteryLevel", self.main_qml)
        self.assertIn("implicitWidth: 36", self.battery_gauge_qml)
        self.assertIn("implicitHeight: 36", self.battery_gauge_qml)
        self.assertIn("const strokeWidth = 3", self.battery_gauge_qml)
        self.assertIn("font.pixelSize: 11", self.battery_gauge_qml)
        self.assertIn("anchors.centerIn: parent", self.battery_gauge_qml)
        self.assertIn("text: root.available", self.battery_gauge_qml)
        for interactive_surface in ("MouseArea", "HoverHandler", "ToolTip"):
            self.assertNotIn(interactive_surface, self.battery_gauge_qml)

    def test_touched_pages_reuse_shared_compact_sources(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        self.assertIn("default property alias contentData", self.section_frame_qml)
        self.assertIn("default property alias editorData", self.form_field_qml)
        for kind in ("bodyKind", "noteKind", "sectionTitleKind", "pageTitleKind"):
            self.assertIn(kind, self.ui_label_qml)

        for page_text in (
            settings,
        ):
            self.assertIn("SectionFrame {", page_text)
            self.assertIn("SettingRow {", page_text)
            self.assertIn("SettingCell {", page_text)

        for page_text in (self.voice_qml,):
            self.assertIn("SectionFrame {", page_text)
            self.assertIn("InlineSettingsRow {", page_text)

        self.assertIn("SelectionComboBox {", self.voice_qml)
        self.assertIn("CompactTextField {", self.voice_qml)
        self.assertIn(
            "property string descriptionObjectName", self.inline_settings_row_qml
        )
        self.assertIn("property alias editorData", self.inline_settings_row_qml)
        self.assertIn("property bool editorColumnVisible", self.inline_settings_row_qml)
        self.assertIn("property int stateColumnWidth", self.inline_settings_row_qml)
        self.assertIn("property int actionColumnWidth", self.inline_settings_row_qml)
        self.assertIn("default property alias actionData", self.inline_settings_row_qml)
        self.assertIn("AbstractButton {", self.mapping_card_qml)
        self.assertIn("implicitHeight: 56", self.mapping_card_qml)
        self.assertIn("readonly property real mappingCardHeight: 56", self.buttons_qml)

    def test_settings_card_section_titles_share_one_compact_style(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        self.assertIn("objectName: root.titleObjectName", self.section_frame_qml)
        self.assertIn(
            "font.pixelSize: 12", self.section_frame_qml
        )
        self.assertIn("font.weight: Font.DemiBold", self.section_frame_qml)
        self.assertEqual(settings.count("SettingsSectionTitle {"), 0)
        self.assertEqual(self.voice_qml.count("SettingsSectionTitle {"), 0)
        for object_name in (
            "desktopBehaviorSectionTitle",
            "softwareAssistSectionTitle",
        ):
            self.assertIn(f'titleObjectName: "{object_name}"', settings)
        self.assertIn('objectName: "vokieIntegrationRow"', settings)
        for object_name in (
            "audioPrerequisiteSectionTitle",
            "voiceKeySectionTitle",
            "voiceProfileSectionTitle",
        ):
            self.assertIn(f'titleObjectName: "{object_name}"', self.voice_qml)

    def test_single_mapping_uses_the_shared_key_title(self):
        self.assertIn(
            "font.pixelSize: root.tokens.fontSizeMappingKey",
            self.mapping_key_label_qml,
        )
        self.assertIn("font.weight: Font.DemiBold", self.mapping_key_label_qml)
        self.assertEqual(self.mapping_card_qml.count("MappingKeyLabel {"), 1)
        self.assertEqual(self.buttons_qml.count("MappingKeyLabel {"), 0)
        self.assertNotIn("comboMapping", self.tokens_qml)

    def test_all_selectors_reuse_one_selected_option_delegate(self):
        # The voice page carries three selectors (output endpoint plus the two
        # inside the voice-key manager) and every one of them reuses the shared
        # decorated delegate instead of rolling its own item delegate.
        self.assertEqual(self.voice_qml.count("SelectionComboBox {"), 3)
        self.assertIn(
            "recommendedIndex: SettingsController.recommendedEndpointIndex",
            self.voice_qml,
        )
        for object_name in ("voiceKeySourceCombo", "voiceKeyDeviceCombo"):
            self.assertIn(f'objectName: "{object_name}"', self.voice_qml)
        self.assertNotIn("delegate: ItemDelegate {", self.voice_qml)
        self.assertIn(
            "font.weight: index === root.effectiveIndex ? Font.DemiBold : Font.Normal",
            self.selection_combo_qml,
        )
        self.assertIn("property int effectiveIndex: currentIndex", self.selection_combo_qml)
        self.assertIn("property bool showEffectiveMarker: false", self.selection_combo_qml)
        self.assertIn("recommendedIndex >= 0 && index >= 0", self.selection_combo_qml)
        self.assertIn('qsTr("（推荐）")', self.selection_combo_qml)
        self.assertIn("displayText: decoratedText(currentIndex, currentText)", self.selection_combo_qml)
        self.assertEqual(self.buttons_qml.count("SelectionComboBox {"), 0)
        self.assertNotIn("SettingsController.comboModifierOptions", self.buttons_qml)
        self.assertNotIn("SettingsController.voiceProgramOptions", self.voice_qml)

    def test_log_export_has_one_formal_entry_point(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        self.assertNotIn("SettingsController.exportLogs(", self.device_qml)
        self.assertNotIn("SettingsController.exportLogs(", self.voice_qml)
        self.assertNotIn("SettingsController.exportLogs(", self.buttons_qml)
        self.assertEqual(
            settings.count("SettingsController.exportLogs(selectedFile)"),
            1,
        )
        self.assertIn('fileMode: FileDialog.SaveFile', settings)
        self.assertIn('qsTr("导出日志")', settings)
        self.assertIn('titleText: qsTr("诊断日志")', settings)
        self.assertEqual(settings.count('SettingsController.openLogLocation()'), 1)
        self.assertIn('text: qsTr("打开日志位置")', settings)

    def test_device_start_and_virtual_audio_apply_keep_distinct_commands(self):
        self.assertIn("SettingsController.startBridge()", self.device_qml)
        self.assertNotIn("SettingsController.saveSettings()", self.device_qml)
        self.assertIn(
            "SettingsController.selectAndPersistOutputEndpointIndex(",
            self.voice_qml,
        )
        self.assertNotIn("SettingsController.saveSettings()", self.voice_qml)
        self.assertIn("自动连接已选遥控器，接收按键和语音", self.device_qml)
        self.assertNotIn(
            "descriptionText: SettingsController.launchStatusText", self.device_qml
        )
        self.assertNotIn("saveAndLaunch", self.device_qml)
        self.assertIn("SettingsController.stopBridge()", self.device_qml)

    def test_diagnostics_keep_details_in_the_rows_that_use_them(self):
        self.assertIn("function currentDeviceDetailText()", self.device_qml)
        self.assertIn("让遥控器按键在电脑上生效", self.device_qml)
        self.assertIn("function checkDetail(checkId, fallback)", self.voice_qml)
        for check_id in ("ble_candidate", "os_version", "raw_input"):
            self.assertIn(f'"{check_id}"', self.device_qml)
        for check_id in ("vb_cable_endpoints", "output_endpoint"):
            self.assertIn(f'"{check_id}"', self.voice_qml)
        self.assertNotIn('checkState("dictation")', self.voice_qml)

    def test_diagnostics_exposes_loopback_as_an_explicit_nonautomatic_action(self):
        # 自检按钮跟「虚拟音频」放在同一行，不再单独占一行。
        self.assertIn('objectName: "virtualAudioRow"', self.voice_qml)
        self.assertIn('objectName: "testVbCableChannelButton"', self.voice_qml)
        self.assertIn('text: qsTr("测试声卡")', self.voice_qml)
        self.assertIn(
            "DiagnosticsController.testVbCableChannelWithBridgeRestart()",
            self.voice_qml,
        )
        self.assertIn("DiagnosticsController.vbCableTestRunning", self.voice_qml)
        self.assertIn('objectName: "bridgeTestConfirmDialog"', self.voice_qml)
        self.assertGreaterEqual(
            self.voice_qml.count("!root.configurationWriteBusy"),
            2,
        )

    def test_service_state_has_one_formal_device_page_location(self):
        self.assertIn('objectName: "remoteServiceRow"', self.device_qml)
        self.assertEqual(self.device_qml.count('objectName: "bridgeActionButton"'), 1)
        self.assertNotIn('objectName: "restartBridgeButton"', self.device_qml)
        self.assertNotIn('objectName: "startBridgeButton"', self.device_qml)
        self.assertIn(
            "SettingsController.bridgeRestartRecommended",
            self.device_qml,
        )
        self.assertIn("SettingsController.restartBridge()", self.device_qml)
        self.assertIn("SettingsController.reconnectBridgeNow()", self.device_qml)
        self.assertIn("SettingsController.bridgeReconnectAvailable", self.device_qml)
        self.assertIn('return qsTr("重新连接")', self.device_qml)
        self.assertIn('return qsTr("重启服务")', self.device_qml)
        self.assertIn('return qsTr("点击“重启服务”")', self.device_qml)
        self.assertIn('return qsTr("已连接")', self.device_qml)
        self.assertIn('case "waiting_remote": return qsTr("未连接")', self.device_qml)
        self.assertNotIn("请按遥控器方向键", self.device_qml)
        self.assertIn('return qsTr("点击“重新连接”")', self.device_qml)
        self.assertNotIn('qsTr("确认中")', self.device_qml)
        self.assertNotIn('return qsTr("等待连接")', self.device_qml)
        self.assertIn("function bridgeNeedsRestartAction()", self.device_qml)
        self.assertIn("SettingsController.buttonReceiverUsable", self.device_qml)
        self.assertIn("if (buttonReceiverWaitsForRemote())", self.device_qml)
        self.assertNotIn("hidTapWaitsForFirstInput", self.device_qml)
        self.assertNotIn('objectName: "mappingBridgeWarning"', self.buttons_qml)
        self.assertNotIn('objectName: "mappingListFrame"', self.buttons_qml)
        self.assertIn("SettingsController.bridgeRunning", self.device_qml)
        self.assertIn('objectName: "remoteServiceSwitch"', self.device_qml)
        self.assertNotIn("语音和真实按键检测不可用", self.buttons_qml)

    def test_device_tiles_keep_their_status_text_readable(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        self.assertIn('objectName: "deviceTiles"', self.device_qml)
        for object_name in ("buttonReceiverRow", "remoteServiceRow"):
            self.assertIn(f'objectName: "{object_name}"', self.device_qml)
        self.assertIn('objectName: "runtimeLogRow"', settings)
        self.assertEqual(self.device_qml.count("component DeviceTile: Rectangle"), 1)
        for too_long in ("版本不兼容", "等待遥控器", "系统不支持"):
            self.assertNotIn(too_long, self.device_qml)

    def test_settings_rows_share_the_global_row_divider(self):
        for row_qml in (
            self.inline_settings_row_qml,
            self.settings_list_row_qml,
        ):
            self.assertIn("SettingsRowDivider {", row_qml)
            self.assertIn("visible: root.showDivider", row_qml)

    def test_device_page_notes_are_short_and_remove_internal_diagnostics(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        for expected in ("登录后后台运行", "自动连接已选遥控器", "点击关闭后继续在后台运行"):
            self.assertIn(expected, settings)
        for expected in (
            "未连接",
            "让遥控器按键在电脑上生效",
            "自动连接已选遥控器，接收按键和语音",
            "点击“重新连接”",
            "点击“重启服务”",
            "点击“重新检查”",
        ):
            self.assertIn(expected, self.device_qml)

        for removed in (
            "需处理",
            "待实测",
            "部分可用",
            "查看连接、按键、音频和程序日志",
            "相当于自动点击一次",
            "默认隐藏到通知区域；需要彻底结束时可改为完全退出",
            "登录后自动在后台运行",
            "打开MoteDeck后自动连接遥控器",
            "设置右上角关闭按钮的行为",
            "正在检查蓝牙设备",
            "正在检查按键",
            "正在启动服务",
            "启动后按键和语音才会生效",
            "改键未生效",
            "普通按键异常",
            "语音连接中",
            "正在确认状态",
            "需重启",
            "请重新启动",
            "重新启动",
            "服务异常",
            "权限异常",
            "语音异常",
        ):
            self.assertNotIn(removed, self.device_qml + settings)

        self.assertIn("SettingsController.rawInputState", self.device_qml)
        self.assertIn("SettingsController.hidTapState", self.device_qml)
        self.assertIn("SettingsController.voiceKeyPhysicalizerState", self.device_qml)
        self.assertNotIn("待唤醒", self.device_qml)
        self.assertNotIn("function bridgeDetailText()", self.device_qml)
        self.assertNotIn("function buttonReceiverDetailText()", self.device_qml)

    def test_main_window_owns_the_single_live_bridge_refresh_timer(self):
        self.assertIn('objectName: "bridgeStatusRefreshTimer"', self.main_qml)
        self.assertIn("? 500 : 600", self.main_qml)
        self.assertIn("running: true", self.main_qml)
        self.assertIn(
            "onTriggered: SettingsController.refreshBridgeState()",
            self.main_qml,
        )
        self.assertIn("onActiveChanged", self.main_qml)
        self.assertIn('objectName: "bridgeLaunchPollTimer"', self.main_qml)
        self.assertIn("interval: 150", self.main_qml)
        self.assertIn("SettingsController.pollBridgeLaunch()", self.main_qml)
        for page_text in (self.device_qml, self.buttons_qml, self.voice_qml):
            self.assertNotIn("refreshBridgeState()", page_text)

    def test_duplicate_launch_restore_runs_through_the_qt_window(self):
        self.assertIn(
            "function onWindowRestoreRequested() { window.restoreWindow() }",
            self.main_qml,
        )
        self.assertIn('objectName: "windowRestoreRequestTimer"', self.main_qml)
        self.assertIn("interval: 150", self.main_qml)
        self.assertIn(
            "onTriggered: SettingsController.pollWindowRestoreRequest()",
            self.main_qml,
        )

    def test_navigation_switches_on_press_without_internal_check_state(self):
        self.assertIn("checkable: false", self.nav_button_qml)
        for inset in ("leftInset", "rightInset", "topInset", "bottomInset"):
            self.assertIn(f"{inset}: 0", self.nav_button_qml)
        self.assertIn('objectName: root.objectName + "_background"', self.nav_button_qml)
        self.assertEqual(self.main_qml.count("onPressed: window.requestPage("), 5)
        for index in range(5):
            self.assertEqual(self.main_qml.count(f"onPressed: window.requestPage({index})"), 1)
        self.assertNotIn("onPressed: tabBar.currentIndex =", self.main_qml)
        self.assertNotIn("onClicked: tabBar.currentIndex =", self.main_qml)

    def test_navigation_and_unsaved_exit_wait_for_cleanup_and_lock_during_save(self):
        self.assertIn("function requestPage(index)", self.main_qml)
        self.assertIn("SettingsController.stopInputCapture()", self.main_qml)
        self.assertIn("function onInputCleanupReady()", self.main_qml)
        self.assertIn("function onInputCleanupFailed(message)", self.main_qml)
        self.assertIn("pendingExitPrompt", self.main_qml)
        self.assertIn("pendingExitAutoSave", self.main_qml)
        self.assertGreaterEqual(
            self.main_qml.count("!SettingsController.settingsSaveBusy"),
            4,
        )
        self.assertIn(
            "dismissalEnabled: !SettingsController.settingsSaveBusy && !exitCommitInProgress",
            self.main_qml,
        )
        settings_dialog_qml = (Path(qt_settings_app.__file__).resolve().parent / "qml" / "SettingsDialog.qml").read_text(encoding="utf-8")
        self.assertIn(
            "closePolicy: dismissalEnabled ? Popup.CloseOnEscape : Popup.NoAutoClose",
            settings_dialog_qml,
        )
        save_function = self.main_qml[
            self.main_qml.index("function saveAndExit()"):
            self.main_qml.index("function discardAndExit()")
        ]
        self.assertNotIn("unsavedExitDialog.close()", save_function)
        self.assertIn("onSaveSettingsAndExitFinished", self.main_qml)
        exit_function = self.main_qml[
            self.main_qml.index("function requestFullExit()"):
            self.main_qml.index("function saveAndExit()")
        ]
        busy_index = exit_function.index("SettingsController.settingsSaveBusy")
        dirty_index = exit_function.index("SettingsController.settingsDirty")
        self.assertLess(busy_index, dirty_index)
        self.assertIn(
            "SettingsController.canAutoSaveMappingBeforeExit()",
            exit_function,
        )
        self.assertIn("saveAndExit()", exit_function)
        self.assertIn("window.beginApplicationExit()", exit_function)
        begin_exit_function = self.main_qml[
            self.main_qml.index("function beginApplicationExit()"):
            self.main_qml.index("function requestFullExit()")
        ]
        self.assertIn("window.hide()", begin_exit_function)
        self.assertIn(
            "SettingsController.requestApplicationExit()", begin_exit_function
        )
        self.assertIn("property bool applicationExitInProgress: false", self.main_qml)
        self.assertIn(
            "window.applicationExitInProgress = true", begin_exit_function
        )
        self.assertGreaterEqual(
            self.main_qml.count("&& !window.applicationExitInProgress"),
            2,
        )
        self.assertGreaterEqual(
            self.main_qml.count("window.applicationExitInProgress = false"),
            2,
        )
        self.assertIn(
            "function onMaintenanceExitRequested() { window.requestFullExit() }",
            self.main_qml,
        )
        self.assertIn(
            "SettingsController.cancelPendingMaintenanceExit()",
            self.main_qml,
        )
        self.assertGreaterEqual(
            self.main_qml.count("SettingsController.cancelPendingMaintenanceExit()"),
            3,
        )

    def test_settings_page_owns_desktop_behavior_and_diagnostic_options(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        self.assertIn('objectName: "desktopBehaviorSection"', settings)
        self.assertIn(
            'titleObjectName: "desktopBehaviorSectionTitle"', settings
        )
        self.assertIn('titleText: qsTr("常用")', settings)
        self.assertIn('objectName: "launchAtLoginSwitch"', settings)
        self.assertNotIn('objectName: "launchBridgeOnAppStartSwitch"', settings)
        self.assertIn('objectName: "diagnosticTraceSwitch"', settings)
        self.assertIn('objectName: "closeBehaviorSwitch"', settings)
        self.assertIn("SettingsController.setLaunchAtLogin", settings)
        self.assertNotIn("SettingsController.setLaunchBridgeOnAppStart", settings)
        self.assertIn("SettingsController.setDiagnosticTraceEnabled", settings)
        self.assertIn("SettingsController.setCloseBehaviorIndex", settings)
        self.assertIn('titleText: qsTr("遥控器服务自动启动")', settings)
        self.assertIn("自动连接已选遥控器", settings)
        self.assertNotIn("与随 Windows 启动互不绑定", settings)
        self.assertNotIn("GeneralPage", self.main_qml)
        self.assertNotIn('objectName: "generalTabButton"', self.main_qml)
        self.assertIn('objectName: "systemTrayIcon"', self.main_qml)
        self.assertIn("window.showNormal()", self.main_qml)
        self.assertIn(
            "reason !== Platform.SystemTrayIcon.Context",
            self.main_qml,
        )
        self.assertIn("SettingsController.requestApplicationExit()", self.main_qml)
        self.assertIn("SettingsController.applicationExitConfirmed", self.main_qml)

        runtime_log_index = settings.index(
            'objectName: "runtimeLogRow"'
        )
        general_title_index = settings.index(
            'titleObjectName: "desktopBehaviorSectionTitle"'
        )
        first_option_index = settings.index(
            'objectName: "launchAtLoginRow"'
        )
        self.assertLess(runtime_log_index, general_title_index)
        self.assertLess(general_title_index, first_option_index)
        self.assertNotIn("iconGlyph:", settings)
        self.assertNotIn("property string iconGlyph", self.settings_list_row_qml)
        self.assertNotIn("IconGlyph {", self.settings_list_row_qml)

    def test_private_settings_has_about_and_log_entries_but_no_updater_or_rescue(self):
        qml_dir = qt_settings_app._qml_directory()
        settings = (qml_dir / "SettingsPage.qml").read_text(encoding="utf-8")
        self.assertIn('objectName: "deviceUsageLink"', settings)
        self.assertIn("onClicked: aboutDialog.open()", settings)
        self.assertIn('objectName: "deviceOpenLogButton"', settings)
        self.assertIn('objectName: "logExportDialog"', settings)
        for path in qt_settings_app._qml_directory().rglob("*.qml"):
            with self.subTest(qml=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertRegex(source, r"\S")
                self.assertNotRegex(
                    source,
                    r"(?i)application_?update|startupUpdateTimer|rescue|检查更新|下载更新|救援",
                )

    def test_windows_prefers_the_segoe_variable_ui_font(self):
        self.assertIn('Qt.platform.os === "windows"', self.tokens_qml)
        self.assertIn(
            'Qt.fontFamilies().indexOf("Segoe UI Variable Text") >= 0',
            self.tokens_qml,
        )
        self.assertIn(
            'hasSegoeVariable ? "Segoe UI Variable Text" : "Segoe UI"',
            self.tokens_qml,
        )

    def test_dialogs_share_the_fluent_close_button(self):
        self.assertIn('glyph: "\\uE711"', self.dialog_close_button_qml)
        self.assertIn('Accessible.name: qsTr("关闭")', self.dialog_close_button_qml)
        self.assertNotIn("ToolTip", self.dialog_close_button_qml)
        self.assertIn("renderType: Text.QtRendering", self.icon_glyph_qml)
        self.assertEqual(self.buttons_qml.count("DialogCloseButton {"), 1)
        self.assertEqual(self.voice_qml.count("SettingsDialog {"), 8)
        vokie_dialog = (qt_settings_app._qml_directory() / "VokieIntegrationDialog.qml").read_text(encoding="utf-8")
        self.assertIn("SettingsDialog {", vokie_dialog)
        self.assertIn('closeButtonObjectName: "closeVokieIntegrationButton"', vokie_dialog)

    def test_tooltips_are_compact_and_follow_each_truncated_text(self):
        self.assertIn("ToolTip {", self.compact_tooltip_qml)
        # 普通提示延迟 450ms、5 秒后收起；persistent 的帮助提示立刻出现且不超时。
        self.assertIn("delay: root.persistent ? 0 : 450", self.compact_tooltip_qml)
        self.assertIn(
            "timeout: root.persistent ? 2147483647 : 5000",
            self.compact_tooltip_qml,
        )
        self.assertIn("tipFontSize: tokens ? tokens.fontSizeSmall : 11", self.compact_tooltip_qml)
        self.assertEqual(self.compact_tooltip_qml.count("font.pixelSize: root.tipFontSize"), 2)
        self.assertIn("gap: tokens ? tokens.spacingSmall : 6", self.compact_tooltip_qml)
        self.assertIn(
            "y: -implicitHeight - root.gap "
            "- tooltipBackground.border.width",
            self.compact_tooltip_qml,
        )
        for inset in ("leftInset", "rightInset", "topInset", "bottomInset"):
            self.assertIn(f"{inset}: 0", self.compact_tooltip_qml)
        self.assertIn("maximumTextWidth: 260", self.compact_tooltip_qml)
        # 重做后的按键页只剩工具栏驱动状态旁边的一处提示：旧编辑区的
        # 四列表头提示随三行下拉一起删掉了。
        self.assertEqual(self.buttons_qml.count("CompactToolTip {"), 1)
        self.assertIn("id: injectModeTitle", self.buttons_qml)
        self.assertIn("font.pixelSize: tokens.fontSizeControl", self.buttons_qml)
        self.assertNotIn("ToolTip.visible", self.buttons_qml)
        self.assertIn("(gestureHover.hovered || valueHover.hovered) && !cell.empty", self.mapping_card_qml)
        self.assertIn("cell.usingNote || valueBlock.label.truncated", self.mapping_card_qml)
        self.assertNotIn("actionHover", self.mapping_card_qml)
        for row_qml in (
            self.inline_settings_row_qml,
            self.settings_list_row_qml,
            self.diagnostic_result_row_qml,
        ):
            self.assertIn("HoverHandler { id: titleHover }", row_qml)
            self.assertGreaterEqual(row_qml.count("CompactToolTip {"), 2)
            self.assertIn("titleHover.hovered && titleLabel.truncated", row_qml)
            self.assertNotIn("ToolTip.visible", row_qml)
        self.assertIn("descriptionHover.hovered && descriptionLabel.truncated", self.inline_settings_row_qml)
        self.assertIn("descriptionHover.hovered && descriptionLabel.truncated", self.settings_list_row_qml)
        self.assertIn("detailHover.hovered && detailLabel.truncated", self.diagnostic_result_row_qml)
        self.assertIn("globalStatusHover.hovered", self.main_qml)
        self.assertIn("globalStatusText.truncated", self.main_qml)

    def test_buttons_editor_exposes_a_per_button_injection_backend(self):
        self.assertIn('objectName: "actionEditorInjectModeCombo"', self.buttons_qml)
        self.assertIn("model: SettingsController.injectModeOptions", self.buttons_qml)
        self.assertIn(
            "SettingsController.buttonInjectMode(buttonIdValue)", self.buttons_qml
        )
        self.assertIn(
            "SettingsController.setButtonInjectMode(buttonId, injectMode)",
            self.buttons_qml,
        )
        self.assertIn("injectMode !== originalInjectMode", self.buttons_qml)
        # A missing driver never prints a reason: the option is greyed out and
        # cannot be picked at all, and the editor simply keeps the old value.
        self.assertNotIn('objectName: "actionEditorInjectModeHint"', self.buttons_qml)
        self.assertNotIn("injectModeHintText", self.buttons_qml)
        self.assertIn("readonly property bool winuhidBlocked", self.buttons_qml)
        self.assertIn("actionEditor.isModeBlocked(", self.buttons_qml)
        self.assertIn("syncInjectModeToActions()", self.buttons_qml)
        self.assertNotIn("injectModeBlockReason", self.buttons_qml)
        self.assertNotIn(
            "未安装 WinUHid 虚拟键盘驱动，仅可用 SendInput", self.buttons_qml
        )
        self.assertIn(
            "option.available === false", self.buttons_qml
        )

    def test_buttons_editor_exposes_driver_manager_dialog(self):
        # 两种驱动都收进右下角的二级弹窗里，由用户自己决定装哪一种。
        self.assertIn('objectName: "driverManagerButton"', self.buttons_qml)
        self.assertIn('objectName: "driverManagerDialog"', self.buttons_qml)
        self.assertIn("driverManagerDialog.open()", self.buttons_qml)
        self.assertIn('objectName: "driverManagerWinUHidButton"', self.buttons_qml)
        self.assertIn('objectName: "driverManagerWinUHidState"', self.buttons_qml)
        self.assertIn('objectName: "driverManagerInterceptionButton"', self.buttons_qml)
        self.assertIn('objectName: "driverManagerInterceptionState"', self.buttons_qml)
        self.assertIn(
            "SettingsController.installWinUHidDriver()", self.buttons_qml
        )
        self.assertIn(
            "SettingsController.uninstallWinUHidDriver()", self.buttons_qml
        )
        self.assertIn(
            "SettingsController.installInterceptionDriver()", self.buttons_qml
        )
        self.assertIn(
            "SettingsController.uninstallInterceptionDriver()", self.buttons_qml
        )
        # The buttons are disabled unless the matching package ships with this
        # build, and the reason is surfaced to the user.
        self.assertIn(
            "enabled: SettingsController.winuhidInstallerAvailable", self.buttons_qml
        )
        self.assertIn(
            "enabled: SettingsController.interceptionInstallerAvailable",
            self.buttons_qml,
        )
        self.assertIn(
            "SettingsController.winuhidInstallerUnavailableReason", self.buttons_qml
        )
        self.assertIn(
            "SettingsController.interceptionInstallerUnavailableReason",
            self.buttons_qml,
        )
        # 弹窗里要写清两种驱动各自的适用场景与利弊。
        self.assertIn('qsTr("WinUHid 虚拟键盘")', self.buttons_qml)
        self.assertIn('qsTr("Interception 键盘过滤驱动")', self.buttons_qml)
        self.assertIn('qsTr("优势：', self.buttons_qml)
        self.assertIn('qsTr("局限：', self.buttons_qml)
        self.assertIn("root.winuhidDriverMessage = result.message", self.buttons_qml)

    def test_icon_glyph_has_windows_10_font_fallback(self):
        self.assertIn('Qt.fontFamilies().indexOf("Segoe Fluent Icons")', self.icon_glyph_qml)
        self.assertIn('Qt.fontFamilies().indexOf("Segoe MDL2 Assets")', self.icon_glyph_qml)
        self.assertIn("font.family: iconFontFamily", self.icon_glyph_qml)

    def test_device_page_shows_real_service_state_and_start_progress(self):
        self.assertIn('qsTr("待启动服务")', self.device_qml)
        self.assertIn('return "service_stopped"', self.device_qml)
        self.assertIn('tokens.darkMode ? "#facc15" : "#ca8a04"', self.device_qml)
        self.assertIn("SettingsController.bridgeLaunchBusy", self.device_qml)
        self.assertIn("SettingsController.bridgeConnected", self.device_qml)
        self.assertIn("SettingsController.bridgeRunning", self.device_qml)
        self.assertIn("SettingsController.bridgeLaunchPhase", self.device_qml)
        self.assertIn('qsTr("启动中…")', self.device_qml)
        self.assertIn("enabled: !SettingsController.bridgeLaunchBusy", self.device_qml)

    def test_voice_page_states_real_windows_boundaries_without_fake_grants(self):
        self.assertIn('objectName: "openMicrophonePrivacyButton"', self.voice_qml)
        self.assertIn('titleText: qsTr("麦克风权限")', self.voice_qml)
        self.assertNotIn('stateText: qsTr("待确认")', self.voice_qml)
        self.assertNotIn('? qsTr("无需设置")', self.voice_qml)
        self.assertIn(
            "SettingsController.hotkeyCaptureActive", self.shortcut_recorder_qml
        )
        self.assertIn(
            'qsTr("请按下希望遥控器发送的键盘快捷键")', self.shortcut_recorder_qml
        )
        self.assertIn('qsTr("点击“安装”")', self.voice_qml)
        # 未安装显示两字「安装」，已安装显示两字「卸载」。
        self.assertRegex(
            self.voice_qml,
            r'text: root\.virtualAudioInstalled\s*\n\s*\?\s*qsTr\("卸载"\) : qsTr\("安装"\)',
        )
        self.assertIn('qsTr("请重新选择端点")', self.voice_qml)
        self.assertIn('qsTr("点击“重新检查”")', self.voice_qml)
        self.assertIn('qsTr("请手动验证")', self.voice_qml)
        self.assertNotIn('text: qsTr("语音试说")', self.voice_qml)
        self.assertNotIn('qsTr("需处理")', self.voice_qml)
        self.assertNotIn('qsTr("待完成")', self.voice_qml)
        for misleading_claim in (
            "已授权",
            "MoteDeck需要管理员权限",
            "VB-CABLE 安装成功",
        ):
            self.assertNotIn(misleading_claim, self.voice_qml)
        # The rewrite retired every provider-specific row, dialog, and grant.
        for retired in (
            'objectName: "openVoiceProgramSettingsButton"',
            'objectName: "openSoundInputSettingsButton"',
            'objectName: "voiceProgramSpecificRow"',
            'objectName: "voiceProgramLaunchText"',
            'objectName: "speakTestDialog"',
        ):
            self.assertNotIn(retired, self.voice_qml)

    def test_voice_slot_state_does_not_treat_an_unsaved_slot_as_failure(self):
        self.assertNotIn("voiceProgramStatusCode", self.voice_qml)
        self.assertNotIn("running_not_ready", self.voice_qml)
        self.assertIn("tokens.successColor", self.voice_qml)
        # A key that was never recorded shows a neutral hint, not a failure
        # caption; a key owned by a connected plugin explains where it comes
        # from instead of inviting a manual capture.
        squashed = " ".join(self.voice_qml.split())
        self.assertIn(
            'placeholderText: keyCard.pluginLocked ? qsTr("由插件提供") '
            ': qsTr("尚未录入")',
            squashed,
        )

    def test_device_and_voice_guidance_use_the_shared_page_navigation(self):
        self.assertIn("signal openButtonsRequested()", self.device_qml)
        self.assertIn("onOpenButtonsRequested: window.requestPage(1)", self.main_qml)
        self.assertIn("signal openDeviceRequested()", self.voice_qml)
        self.assertIn("signal openButtonsRequested()", self.voice_qml)
        self.assertIn("onOpenDeviceRequested: window.requestPage(0)", self.main_qml)
        self.assertGreaterEqual(
            self.main_qml.count("onOpenButtonsRequested: window.requestPage(1)"),
            2,
        )

    def test_buttons_page_keeps_the_mapping_cards_and_photo_sidebar(self):
        for object_name in ("photoSidebar", "photoFrame", "photoImage"):
            self.assertIn(f'objectName: "{object_name}"', self.buttons_qml)
        self.assertIn("SettingsController.photoSource", self.buttons_qml)
        self.assertIn("SettingsController.photoAvailable", self.buttons_qml)
        self.assertIn('objectName: "photoHotspot_" + buttonId', self.buttons_qml)
        self.assertIn(
            'objectName: "photoHotspotMarker_" + photoHotspot.buttonId',
            self.buttons_qml,
        )
        self.assertIn('objectName: "mappingLines"', self.buttons_qml)
        self.assertIn('objectName: "activeMappingLine"', self.buttons_qml)
        self.assertIn("function connectorControlRadius(startX, endX)", self.buttons_qml)
        self.assertIn("function connectorRoute(card, hotspot, coordinateItem)", self.buttons_qml)
        self.assertEqual(self.buttons_qml.count("ctx.bezierCurveTo("), 1)
        self.assertNotIn("ctx.quadraticCurveTo(", self.buttons_qml)
        self.assertNotIn("ctx.lineTo(endX", self.buttons_qml)
        self.assertIn('ctx.lineCap = "round"', self.buttons_qml)
        self.assertIn("ctx.lineWidth = active ? 1.5 : 1", self.buttons_qml)
        self.assertIn("hotspotX * photoImage.paintedWidth", self.buttons_qml)
        self.assertIn("hotspotY * photoImage.paintedHeight", self.buttons_qml)
        self.assertIn("visible: photoHotspot.isSelected", self.buttons_qml)
        self.assertIn('objectName: "leftMappingCards"', self.buttons_qml)
        self.assertIn('objectName: "rightMappingCards"', self.buttons_qml)
        self.assertIn("MappingCard {", self.buttons_qml)
        self.assertIn("leftCardRepeater.itemAt(i)", self.buttons_qml)
        self.assertIn("rightCardRepeater.itemAt(i)", self.buttons_qml)
        self.assertIn("photoHotspotRepeater.itemAt(i)", self.buttons_qml)
        self.assertNotIn("function targetY(buttonId)", self.buttons_qml)
        self.assertIn("root.selected ? root.tokens.accentSoft", self.mapping_card_qml)
        self.assertIn("border.color: root.tokens.halo", self.mapping_card_qml)
        self.assertIn("root.tokens.cardBorder", self.mapping_card_qml)
        self.assertIn("leftPadding: 8", self.mapping_card_qml)
        self.assertIn("columnSpacing: 6", self.mapping_card_qml)
        self.assertIn("rowSpacing: 0", self.mapping_card_qml)
        self.assertIn("root.tokens.surfaceMuted", self.mapping_card_qml)
        self.assertIn("MappingKeyLabel {", self.mapping_card_qml)
        self.assertIn("fontFamilyMono", self.mapping_card_qml)
        self.assertIn('"Delete": "Del"', self.mapping_card_qml)
        self.assertIn('"Delete（退格）": "Del"', self.mapping_card_qml)
        self.assertIn('noteText.trim() !== "未命名"', self.mapping_card_qml)
        self.assertIn("VoicePausedCell", self.mapping_card_qml)
        self.assertIn('qsTr("语音模式下暂停")', self.mapping_card_qml)
        for column_name in ("单击", "双击", "长按"):
            self.assertIn(f'qsTr("{column_name}")', self.mapping_card_qml)
        self.assertIn('objectName: exposeObjectNames ? "editMapping_" + cardId', self.mapping_card_qml)

    def test_action_combo_group_headers_do_not_add_model_rows(self):
        self.assertIn(
            "SettingsController.actionOptionGroupTitle(String(modelData))",
            self.buttons_qml,
        )
        self.assertIn("groupTitle !== SettingsController.actionOptionGroupTitle(", self.buttons_qml)
        self.assertIn("Math.ceil(tokens.fontSizeTiny) + tokens.spacingMedium", self.buttons_qml)
        self.assertIn("topPadding: groupHeaderHeight", self.buttons_qml)
        self.assertIn("bottomPadding: 0", self.buttons_qml)
        self.assertIn("color: tokens.textSecondary", self.buttons_qml)
        self.assertIn("color: tokens.border", self.buttons_qml)
        self.assertIn("height: optionDelegate.groupHeaderHeight", self.buttons_qml)
        self.assertNotIn('ListElement { text: "按键操作"', self.buttons_qml)

    def test_visible_mapping_inputs_share_the_grouped_action_sources(self):
        # 普通动作下拉共用分组列表，语音模式切换由话筒点按入口处理。
        self.assertNotIn(
            "SettingsController.voiceOtherKeySwitch", self.buttons_qml
        )
        # 重做后的面板只有一份分组动作列表，三种手势共用它。
        self.assertEqual(
            self.buttons_qml.count(
                "SettingsController.primaryActionOptionsFor(buttonId)"
            ),
            1,
        )
        self.assertNotIn("SettingsController.secondaryActionOptionsFor(", self.buttons_qml)
        self.assertNotIn("SettingsController.longPressActionOptionsFor(", self.buttons_qml)
        self.assertIn("actionEditor.buttonId", self.buttons_qml)
        self.assertEqual(self.buttons_qml.count("cardId: buttonId"), 2)
        self.assertIn('objectName: "actionEditorDialog"', self.buttons_qml)
        self.assertIn('readonly property string headerText: buttonName.length > 0', self.buttons_qml)
        self.assertIn('text: actionEditor.headerText', self.buttons_qml)
        self.assertIn("ShortcutRecorderDialog {", self.buttons_qml)
        self.assertIn('text: recorder.headerText', self.shortcut_recorder_qml)
        self.assertNotIn('text: actionEditor.title', self.buttons_qml)
        self.assertNotIn('text: shortcutRecorder.title', self.buttons_qml)
        self.assertNotIn('text: "×"', self.buttons_qml)
        self.assertNotIn('text: "X"', self.buttons_qml)
        self.assertEqual(self.buttons_qml.count("DialogCloseButton {"), 1)
        self.assertIn("optionDelegate.highlighted", self.buttons_qml)
        self.assertNotIn('objectName: "mappingListFrame"', self.buttons_qml)
        self.assertIn("property int count: SettingsController.isRc003Device ? 13 : 15", self.buttons_qml)
        self.assertNotIn("ListView {", self.buttons_qml)
        self.assertNotIn('objectName: "voiceSettingsPanel"', self.buttons_qml)
        self.assertNotIn('objectName: "voiceProgramDialog"', self.buttons_qml)
        self.assertIn('objectName: "voiceKeyHotkeyField"', self.voice_qml)
        self.assertIn('objectName: "recordVoiceHotkeyButton"', self.voice_qml)
        self.assertIn("SettingsController.restoreMappingDefaults()", self.buttons_qml)
        self.assertIn('qsTr("检测按键")', self.buttons_qml)
        self.assertNotIn('objectName: "saveMappingButton"', self.buttons_qml)
        self.assertNotIn('text: qsTr("保存映射")', self.buttons_qml)
        self.assertIn('objectName: "retryMappingAutoSaveButton"', self.main_qml)
        self.assertIn("SettingsController.retryMappingAutoSave()", self.main_qml)

    def test_buttons_page_device_track_precedes_single_mapping_and_actions(self):
        switch_index = self.buttons_qml.index('objectName: "mappingAppsBar"')
        single_index = self.buttons_qml.index('objectName: "mappingList"')
        actions_index = self.buttons_qml.index('objectName: "mappingActionsPanel"')
        apps_bar_source = self.buttons_qml[switch_index:single_index]

        self.assertLess(switch_index, single_index)
        self.assertLess(single_index, actions_index)
        self.assertIn("MappingAppsBar {", self.buttons_qml)
        self.assertLess(
            self.buttons_qml.index('objectName: "mappingPageHeader"'),
            self.buttons_qml.index('objectName: "mappingAppsBar"'),
        )
        self.assertIn("SettingsController.selectMappingEditTarget(", self.mapping_apps_bar_qml)
        # 仅图标 + 悬停提示 + 左右逐格：不再有常驻文字与进度条
        self.assertIn('objectName: "mappingChip_global"', self.mapping_apps_bar_qml)
        self.assertIn('objectName: "mappingAppsTrack"', self.mapping_apps_bar_qml)
        self.assertIn("track.stepBy(1)", self.mapping_apps_bar_qml)
        self.assertIn("track.stepBy(-1)", self.mapping_apps_bar_qml)
        self.assertIn("interactive: false", self.mapping_apps_bar_qml)
        self.assertIn('objectName: "mappingAppToolTip"', self.mapping_apps_bar_qml)
        self.assertIn('objectName: "addMappingAppButton"', self.mapping_apps_bar_qml)
        self.assertNotIn('objectName: "mappingChip_" + (index - 1)', self.buttons_qml)
        self.assertNotIn("ScrollBar {", self.mapping_apps_bar_qml)
        for stale in (
            'objectName: "rc003DeviceButton"',
            'objectName: "futureDeviceButton"',
            'objectName: "comboMappingList"',
            'objectName: "mappingViewSwitcher"',
        ):
            self.assertNotIn(stale, self.buttons_qml)
        self.assertNotIn('objectName: "comboActionEditor_" + buttonId', self.buttons_qml)

    def test_voice_hotkey_field_is_owned_by_the_voice_page(self):
        self.assertIn('placeholderText: keyCard.pluginLocked', self.voice_qml)
        self.assertIn(
            'placeholderText: keyCard.pluginLocked ? qsTr("由插件提供") '
            ': qsTr("尚未录入")',
            " ".join(self.voice_qml.split()),
        )
        self.assertIn('objectName: "voiceKeyHotkeyField"', self.voice_qml)
        self.assertIn('objectName: "recordVoiceHotkeyButton"', self.voice_qml)
        self.assertIn(
            "SettingsController.formatHotkeyText(",
            self.voice_qml,
        )
        self.assertIn(
            "voiceShortcutRecorder.openRecorder()",
            self.voice_qml,
        )
        self.assertIn(
            "SettingsController.setVoiceSlotHotkey(",
            self.voice_qml,
        )
        # 语音页复用按键页的二级录入弹窗，不再自己抢焦点直接录入。
        self.assertIn('objectName: "voiceShortcutRecorderDialog"', self.voice_qml)
        self.assertNotIn("SettingsController.startHotkeyCapture()", self.voice_qml)
        self.assertNotIn("windowsDictationSelected", self.voice_qml)
        self.assertNotIn("voiceProgramOptions", self.voice_qml)
        self.assertNotIn('objectName: "voiceKeyHotkeyField"', self.buttons_qml)
        self.assertNotIn('objectName: "holdVoiceHotkeyField"', self.buttons_qml)

    def test_voice_and_mode_cycle_actions_lock_the_mapping_page_recorders(self):
        # 语音键的快捷键只能在语音页录入：三行“录入”一起锁掉。
        self.assertIn(
            "readonly property bool primaryHotkeyLocked:\n"
            "            primaryIsVoice",
            self.buttons_qml,
        )
        # “语音模式切换”只锁它自己那一行。
        self.assertIn(
            "SettingsController.isVoiceModeCycleText(normalizedDoubleText)",
            self.buttons_qml,
        )
        self.assertIn(
            "SettingsController.isVoiceModeCycleText(normalizedLongText)",
            self.buttons_qml,
        )
        # 面板只剩一个录制按钮，锁状态跟着当前手势走。
        self.assertIn(
            "enabled: !actionEditor.activeHotkeyLocked",
            self.buttons_qml,
        )
        self.assertIn(
            "onClicked: root.openShortcutRecorder(\n"
            "                        actionEditor.buttonId, actionEditor.rowIndex,\n"
            "                        actionEditor.activeTrigger)",
            self.buttons_qml,
        )

    def test_voice_key_section_has_no_redundant_note_only_row(self):
        self.assertNotIn('objectName: "voiceProgramSpecificRow"', self.voice_qml)
        self.assertNotIn('objectName: "voiceProgramLaunchText"', self.voice_qml)
        self.assertNotIn("voiceProgramLaunchDescription", self.voice_qml)
        key_block = self.voice_qml.split(
            'objectName: "voiceKeySection"', 1
        )[1].split('objectName: "voiceBottomSpacer"', 1)[0]
        self.assertIn('objectName: "manageVoiceKeysButton"', key_block)
        self.assertIn('text: qsTr("编辑语音键")', key_block)
        self.assertIn('text: qsTr("管理档案")', self.voice_qml)

    def test_voice_rows_use_the_shared_fixed_action_column(self):
        self.assertIn(
            "settingsActionColumnWidth: tokens.buttonWidth6Chars",
            self.voice_qml,
        )
        self.assertRegex(
            self.voice_qml,
            r'(?s)objectName: "testVbCableChannelButton".*?text: qsTr\("测试声卡"\)',
        )

    def test_conflicting_audio_work_locks_direct_writes_but_mapping_page_has_no_save_control(self):
        self.assertIn("readonly property bool configurationWriteBusy:", self.voice_qml)
        for busy_source in (
            "DiagnosticsController.driverActionRunning",
            "DiagnosticsController.vbCableTestRunning",
            "SettingsController.bridgeLaunchBusy",
            "SettingsController.endpointPreflightBusy",
        ):
            self.assertIn(busy_source, self.voice_qml)
        self.assertGreaterEqual(
            self.voice_qml.count("!root.configurationWriteBusy"),
            6,
        )
        self.assertIn(
            "&& !root.voiceHotkeyBusy",
            self.voice_qml,
        )
        self.assertIn(
            "&& !SettingsController.endpointPreflightBusy",
            self.device_qml,
        )
        self.assertIn(
            "&& !DiagnosticsController.driverActionRunning",
            self.device_qml,
        )
        self.assertNotIn('objectName: "saveMappingButton"', self.buttons_qml)
        self.assertNotIn("configurationWriteBusy", self.buttons_qml)




    def test_editor_drawer_keeps_buttonpoint_delay_and_mouse_sim_controls(self):
        buttons = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qml" / "ButtonsPage.qml"
        mapping = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qml" / "MappingCard.qml"
        buttons_qml = buttons.read_text(encoding="utf-8")
        mapping_qml = mapping.read_text(encoding="utf-8")
        for name in (
            "actionEditorDelayRow",
            "actionEditorDelayField",
            "actionEditorDelayReset",
            "actionEditorMouseSimHint",
        ):
            self.assertIn(f'objectName: "{name}"', buttons_qml, name)
        self.assertIn("按住说话，无单击等待", buttons_qml)
        self.assertIn("cardDelayMs", buttons_qml)
        self.assertIn("mouseSim", mapping_qml)
        self.assertIn("delayCommit", mapping_qml)
        self.assertIn("delayReset", mapping_qml)
        self.assertIn("voiceMicButton", mapping_qml)

    def test_playback_unmute_switch_contract_and_voice_page_clipping(self):
        key_block = self.voice_qml.split('objectName: "voiceKeySection"', 1)[1].split(
            'objectName: "voiceBottomSpacer"', 1
        )[0]
        row = key_block.split('objectName: "playbackUnmuteOnVoiceRow"', 1)[1].split(
            'objectName: "voiceCycleShortPressRow"', 1
        )[0]
        self.assertIn('titleText: qsTr("按住微信语音时恢复播放")', row)
        self.assertIn("playbackUnmuteOnVoiceSwitch", row)
        self.assertIn("SettingsController.playbackUnmuteOnVoice", row)
        self.assertIn("SettingsController.setPlaybackUnmuteOnVoice(checked)", row)
        self.assertIn("SettingsController.playbackUnmuteHealthText", row)
        self.assertIn("服务启动时默认开启，关闭后会记住。", row)
        self.assertIn("管理白名单", row)
        self.assertIn("playbackUnmuteAppsDialog.open()", row)
        self.assertIn("适用于白名单中的应用", row)
        self.assertIn("预静音或音量 0 不变", row)
        self.assertIn("会议声音可能外放", row)
        self.assertIn("手动静音也可能被恢复", row)
        self.assertIn("首次恢复后复查一次", row)
        self.assertIn("Accessible.description:", row)
        self.assertNotIn("已通过", row)
        self.assertNotIn("延时", row)
        self.assertNotIn("Slider", row)
        self.assertIn("clip: true", self.voice_qml)
        self.assertIn("voiceBottomSpacer", self.voice_qml)
        self.assertIn("compactVoiceLayout", self.voice_qml)
        self.assertIn('objectName: "voiceFeedbackSlot"', self.voice_qml)
        self.assertIn('objectName: "voiceLevelMeter"', self.voice_qml)
        mouse_page = (
            Path(qt_settings_app.__file__).resolve().parent
            / "qml"
            / "MouseControlPage.qml"
        ).read_text(encoding="utf-8")
        self.assertIn("onAccepted: root.applyCurrentSpeeds()", mouse_page)
        self.assertIn("restoreMode: Binding.RestoreNone", mouse_page)
        self.assertIn("when: !maxField.activeFocus && !root.maxDirty", mouse_page)

class ThreePageSettingsSourceContractTests(unittest.TestCase):
    def setUp(self):
        qml_dir = Path(qt_settings_app.__file__).resolve().parent / "qml"
        self.main_qml = (qml_dir / "main.qml").read_text(encoding="utf-8")
        self.tokens_qml = (qml_dir / "Tokens.qml").read_text(encoding="utf-8")
        self.device_qml = (qml_dir / "DevicePage.qml").read_text(encoding="utf-8")
        self.voice_qml = (qml_dir / "VoicePage.qml").read_text(encoding="utf-8")
        self.buttons_qml = (qml_dir / "ButtonsPage.qml").read_text(encoding="utf-8")
        self.shortcut_recorder_qml = (
            qml_dir / "ShortcutRecorderDialog.qml"
        ).read_text(encoding="utf-8")
        self.inline_row_qml = (qml_dir / "InlineSettingsRow.qml").read_text(
            encoding="utf-8"
        )
        self.mapping_card_qml = (qml_dir / "MappingCard.qml").read_text(
            encoding="utf-8"
        )
        self.compact_button_qml = (qml_dir / "CompactButton.qml").read_text(
            encoding="utf-8"
        )
        self.compact_text_field_qml = (qml_dir / "CompactTextField.qml").read_text(
            encoding="utf-8"
        )
        self.compact_switch_qml = (qml_dir / "CompactSwitch.qml").read_text(
            encoding="utf-8"
        )
        self.selection_combo_qml = (qml_dir / "SelectionComboBox.qml").read_text(
            encoding="utf-8"
        )
        self.section_frame_qml = (qml_dir / "SectionFrame.qml").read_text(
            encoding="utf-8"
        )

    def test_navigation_has_only_device_buttons_and_voice(self):
        for object_name, label in (
            ("deviceTabButton", "设备"),
            ("mappingTabButton", "按键"),
            ("voiceTabButton", "语音"),
        ):
            self.assertIn(f'objectName: "{object_name}"', self.main_qml)
            self.assertIn(f'text: qsTr("{label}")', self.main_qml)
        for retired in (
            "connectionTabButton",
            "permissionsTabButton",
            "diagnosticsTabButton",
            "generalTabButton",
            "PermissionsPage",
            "DiagnosticsPage",
            "GeneralPage",
        ):
            self.assertNotIn(retired, self.main_qml)
        self.assertIn("DevicePage {", self.main_qml)
        self.assertIn("ButtonsPage {", self.main_qml)
        self.assertIn("VoicePage {", self.main_qml)

    def test_window_uses_a_frameless_native_client_shell(self):
        for token_name in (
            "windowFrame",
            "nativeWindowBorder",
            "windowFrameBorder",
            "windowClientRadius",
            "windowFrameGap",
        ):
            self.assertRegex(
                self.tokens_qml,
                rf"property\s+(?:color|int)\s+{token_name}:",
            )
        self.assertIn('objectName: "clientShell"', self.main_qml)
        self.assertIn('objectName: "navigationBar"', self.main_qml)
        self.assertIn('objectName: "contentArea"', self.main_qml)
        self.assertIn('objectName: "titleBar"', self.main_qml)
        self.assertIn('objectName: "titleBarDragArea"', self.main_qml)
        self.assertIn("onActiveChanged: if (active) window.startSystemMove()", self.main_qml)
        self.assertIn("onDoubleTapped: window.toggleMaximized()", self.main_qml)
        self.assertIn('objectName: "maximizeWindowButton"', self.main_qml)
        self.assertNotIn("maximumWidth: 880", self.main_qml)
        self.assertIn("width: 1160", self.main_qml)
        self.assertIn("height: 680", self.main_qml)
        self.assertIn("minimumWidth: 1080", self.main_qml)
        self.assertIn("minimumHeight: 660", self.main_qml)
        self.assertIn("property int windowFrameGap: 0", self.tokens_qml)
        self.assertIn("property int windowClientRadius: 8", self.tokens_qml)
        self.assertNotIn("import QtQuick.Effects", self.main_qml)
        self.assertNotIn("clientShellShadow", self.main_qml)
        self.assertNotIn("windowShadow", self.tokens_qml)

    def test_global_feedback_uses_in_flow_slots_for_buttons_and_voice(self):
        status_bar_source = self.main_qml[
            self.main_qml.index('id: globalStatusBar'):
            self.main_qml.index('id: pageHost')
        ]
        self.assertIn("visible: showFeedback && !useInlineFeedback", status_bar_source)
        self.assertIn("id: inlineFeedbackContent", status_bar_source)
        self.assertIn("function onCurrentIndexChanged", status_bar_source)
        self.assertIn("function onStatusMessageChanged", status_bar_source)
        self.assertEqual(self.main_qml.count("feedbackContent: inlineFeedbackContent"), 2)

    def test_regular_frames_share_one_hairline_width(self):
        for source in (
            self.main_qml,
            self.buttons_qml,
            self.mapping_card_qml,
            self.compact_button_qml,
            self.compact_text_field_qml,
            self.selection_combo_qml,
            self.section_frame_qml,
        ):
            self.assertIn("hairlineWidth", source)
            self.assertNotIn("activeFocus ? 2 : 1", source)
        self.assertNotIn("border.width: 0.75", self.mapping_card_qml)

    def test_device_and_settings_pages_keep_their_respective_rows(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        for object_name in (
            "currentDeviceRow",
            "buttonReceiverRow",
            "remoteServiceRow",
        ):
            self.assertIn(f'objectName: "{object_name}"', self.device_qml)
        for object_name in (
            "runtimeLogRow",
            "launchAtLoginRow",
            "launchBridgeOnAppStartRow",
            "diagnosticTraceRow",
            "closeBehaviorRow",
        ):
            self.assertIn(f'objectName: "{object_name}"', settings)
        for button_name in (
            "refreshDeviceChecksButton",
            "openBluetoothSettingsButton",
            "openButtonSettingsButton",
            "bridgeActionButton",
            "remoteServiceSwitch",
        ):
            self.assertIn(f'objectName: "{button_name}"', self.device_qml)
        self.assertIn('objectName: "deviceOpenLogButton"', settings)
        self.assertNotIn("checkApplicationUpdateButton", self.device_qml + settings)
        self.assertIn("SettingsController.startBridge()", self.device_qml)
        self.assertNotIn("SettingsController.saveSettings()", self.device_qml)
        self.assertIn("SettingsController.stopBridge()", self.device_qml)
        # 页面标题现在由设备页自己绘制（页头 28px），不再放在主窗口。
        self.assertIn('objectName: "devicePageTitle"', self.device_qml)
        self.assertIn("SettingsController.activeRemoteLabel", self.device_qml)
        self.assertIn('qsTr("请打开“遥控器服务”的开关。")', self.device_qml)

    def test_settings_toggles_share_the_compact_accent_switch(self):
        settings = (qt_settings_app._qml_directory() / "SettingsPage.qml").read_text(encoding="utf-8")
        self.assertEqual(settings.count("CompactSwitch {"), 4)
        self.assertNotIn("                    Switch {", settings)
        self.assertIn("implicitWidth: 38", self.compact_switch_qml)
        self.assertIn("implicitHeight: 22", self.compact_switch_qml)
        self.assertIn("? root.tokens.accent", self.compact_switch_qml)
        self.assertIn("? root.tokens.accentText", self.compact_switch_qml)

    def test_sidebar_separator_uses_a_visible_structural_divider(self):
        navigation_source = self.main_qml[
            self.main_qml.index('id: navigationBar'):
            self.main_qml.index('id: pageStack')
        ]
        self.assertIn("width: window.tokens.navigationWidth", navigation_source)
        self.assertIn("width: window.tokens.structuralDividerWidth", navigation_source)
        self.assertIn("color: window.tokens.border", navigation_source)

    def test_diagnostics_are_reused_inside_their_own_rows(self):
        for check_id in ("os_version", "raw_input", "ble_candidate"):
            self.assertIn(f'"{check_id}"', self.device_qml)
        for check_id in (
            "vb_cable_endpoints",
            "output_endpoint",
        ):
            self.assertIn(f'"{check_id}"', self.voice_qml)
        self.assertIn("DiagnosticsController.refreshDiagnostics()", self.device_qml)

    def test_voice_page_has_per_slot_hotkey_rows_without_provider_content(self):
        for object_name in (
            "audioPrerequisiteSection",
            "voiceKeySection",
            "voiceProfileSection",
        ):
            self.assertIn(f'objectName: "{object_name}"', self.voice_qml)
        self.assertIn('objectName: "voiceSlotHotkeyRepeater"', self.voice_qml)
        self.assertIn("model: SettingsController.voiceKeyConfigs", self.voice_qml)
        self.assertIn('objectName: "voiceKeyConfigItem_"', self.voice_qml)
        self.assertIn('objectName: "voiceKeyNameField"', self.voice_qml)
        self.assertIn('objectName: "voiceKeyHotkeyField"', self.voice_qml)
        self.assertIn('objectName: "recordVoiceHotkeyButton"', self.voice_qml)
        self.assertIn("readonly property bool voiceHotkeyBusy", self.voice_qml)
        # The rewrite retired every provider-specific control and the
        # per-device recording-mode rows.
        for retired in (
            'objectName: "voiceProgramSection"',
            'objectName: "voiceProgramCombo"',
            'objectName: "voiceProgramCustomPathRow"',
            'objectName: "openVoiceProgramSettingsButton"',
            'objectName: "rc003RemoteRecordingModeRow"',
            'objectName: "remoteRecordingModeRow"',
        ):
            self.assertNotIn(retired, self.voice_qml)
        for retired_source in (
            "visible: SettingsController.isRc003Device",
            "visible: !SettingsController.isRc003Device",
            "voiceProgramWindowsDictationSelected",
            "selectedVoiceProgramIndex ===",
            "SettingsController.refreshVoiceHotkeyFromProvider()",
            "SettingsController.loadVoiceHotkeyFromProvider()",
            'objectName: "voiceProgramStatusRefreshTimer"',
        ):
            self.assertNotIn(retired_source, self.voice_qml)

    def test_voice_audio_rows_auto_save_and_keep_manual_privacy_only(self):
        for object_name in (
            "installVirtualAudioButton",
            "endpointCombo",
            "openMicrophonePrivacyButton",
            "microphonePrivacyRow",
        ):
            self.assertIn(f'objectName: "{object_name}"', self.voice_qml)
        self.assertIn("recommendedIndex: SettingsController.recommendedEndpointIndex", self.voice_qml)
        self.assertIn(
            "SettingsController.selectAndPersistOutputEndpointIndex(index)",
            self.voice_qml,
        )
        # 「选推荐端点」快捷按钮已去掉，推荐值只在下拉里标出。
        self.assertNotIn('objectName: "applyVirtualAudioButton"', self.voice_qml)
        self.assertNotIn('text: qsTr("选推荐端点")', self.voice_qml)
        self.assertIn(
            "SettingsController.selectedEndpointIndex",
            self.voice_qml,
        )
        self.assertNotIn('text: qsTr("应用")', self.voice_qml)
        self.assertNotIn("SettingsController.saveSettings()", self.voice_qml)
        self.assertNotIn('objectName: "openSoundInputSettingsButton"', self.voice_qml)
        self.assertNotIn('text: qsTr("声音输入")', self.voice_qml)

    def test_voice_page_offers_the_saved_profile_library(self):
        for object_name in (
            "voiceProfileSection",
            "voiceProfileHintRow",
            "manageVoiceProfilesButton",
            "voiceProfileManagerDialog",
            "voiceProfileListScroll",
            "voiceProfileList",
            "voiceProfileDialogMessage",
            "closeVoiceProfileManagerButton",
            "voiceProfileRepeater",
            "voiceProfileLabel",
            "applyVoiceProfileButton",
            "updateVoiceProfileButton",
            "renameVoiceProfileButton",
            "copyVoiceProfileButton",
            "exportVoiceProfileButton",
            "deleteVoiceProfileButton",
            "saveVoiceProfileButton",
            "exportAllVoiceProfilesButton",
            "importVoiceProfileButton",
            "voiceProfileNameDialog",
            "voiceProfileDeleteDialog",
        ):
            self.assertIn(f'objectName: "{object_name}"', self.voice_qml)
        self.assertIn("voiceProfileManagerDialog.open()", self.voice_qml)
        # The profile cards live in the manager dialog, not inline on the page.
        inline_section = self.voice_qml.split('objectName: "voiceProfileSection"')[1]
        inline_section = inline_section.split('objectName: "voiceBottomSpacer"')[0]
        self.assertNotIn("voiceProfileRepeater", inline_section)
        self.assertNotIn("deleteVoiceProfileButton", inline_section)
        self.assertIn("SettingsController.voiceProfiles", self.voice_qml)
        self.assertIn("SettingsController.mappingPresetAction(", self.voice_qml)
        self.assertIn("SettingsController.exportAllMappingPresets(", self.voice_qml)
        self.assertIn("删除后无法撤销", self.voice_qml)
        # Deleting a profile must always go through the confirmation dialog.
        self.assertIn('"delete", voiceProfileDeleteDialog.pendingProfileId',
                      self.voice_qml)

    def test_voice_channel_check_keeps_safe_service_recovery(self):
        for object_name in (
            "bridgeTestConfirmDialog",
            "testVbCableChannelButton",
            "recoverBridgeButton",
        ):
            self.assertIn(f'objectName: "{object_name}"', self.voice_qml)
        self.assertIn(
            "DiagnosticsController.testVbCableChannelWithBridgeRestart()",
            self.voice_qml,
        )
        self.assertNotIn('objectName: "trySpeakingButton"', self.voice_qml)
        self.assertIn('qsTr("测试声卡")', self.voice_qml)
        self.assertIn("vbCableBridgeRecoveryNeeded", self.voice_qml)

    def test_button_page_keeps_real_cards_and_confirms_built_in_defaults(self):
        self.assertIn("MappingCard {", self.buttons_qml)
        self.assertEqual(self.buttons_qml.count("cardId: buttonId"), 2)
        self.assertIn('objectName: "restoreMappingDefaultsDialog"', self.buttons_qml)
        self.assertIn('text: qsTr("重置当前按键布局")', self.buttons_qml)
        self.assertIn("SettingsController.restoreMappingDefaults()", self.buttons_qml)
        self.assertIn("并立即自动保存", self.buttons_qml)
        # 工具栏右侧的导入 / 导出入口复用一个弹窗，只处理当前这一份布局。
        self.assertIn('objectName: "mappingBundleButton"', self.buttons_qml)
        self.assertIn('objectName: "mappingBundleDialog"', self.buttons_qml)
        self.assertIn("SettingsController.exportMappingTarget(", self.buttons_qml)
        self.assertIn("SettingsController.importMappingTarget(", self.buttons_qml)
        self.assertIn("mappingBundleTargetName", self.buttons_qml)
        # Removing an application chip is destructive too, so it must confirm
        # first instead of deleting on a single stray click.
        self.assertIn('objectName: "removeMappingAppConfirmDialog"', self.buttons_qml)
        self.assertIn("removeMappingAppConfirmDialog.open()", self.buttons_qml)
        self.assertIn("SettingsController.removeMappingAppProfile(", self.buttons_qml)
        self.assertIn('objectName: "detectRealKeyButton"', self.buttons_qml)
        self.assertNotIn('objectName: "voiceGestureRestrictionText"', self.buttons_qml)
        self.assertIn('objectName: "mappingFeedbackSlot"', self.buttons_qml)
        self.assertIn("qsTr(SettingsController.keyDetectionText)", self.main_qml)
        self.assertIn(
            "if (!SettingsController.startMappingHotkeyCapture()",
            self.shortcut_recorder_qml,
        )
        self.assertIn(
            'objectName: "shortcutRecorderCaptureModeButton"',
            self.shortcut_recorder_qml,
        )
        self.assertIn(
            'objectName: "shortcutRecorderManualModeButton"',
            self.shortcut_recorder_qml,
        )
        self.assertIn(
            'objectName: "shortcutRecorderManualField"',
            self.shortcut_recorder_qml,
        )
        self.assertIn(
            "SettingsController.normalizeMappingHotkeyText(",
            self.shortcut_recorder_qml,
        )
        self.assertIn(
            'placeholderText: qsTr("例如 Ctrl+[、Win+L 或 左 Ctrl+←")',
            self.shortcut_recorder_qml,
        )
        self.assertRegex(
            self.shortcut_recorder_qml,
            r'(?s)text: qsTr\("取消"\).*?'
            r'onClicked: recorder\.requestClose\(\)',
        )
        self.assertNotIn(
            "SettingsController.keyDetectionActive\n"
            "                                ? SettingsController.keyDetectionText",
            self.buttons_qml,
        )
        self.assertIn('qsTr("语音模式下暂停")', self.mapping_card_qml)

    def test_inline_rows_do_not_restore_the_old_blue_circle_icon(self):
        self.assertNotIn("iconGlyph", self.inline_row_qml)
        self.assertNotIn("radius: 14", self.inline_row_qml)
        self.assertIn("titleText", self.inline_row_qml)
        self.assertIn("descriptionText", self.inline_row_qml)
        self.assertIn("stateText", self.inline_row_qml)

    def test_inline_diagnostic_notes_strip_terminal_sentence_marks(self):
        normalization = 'replace(/[。；;]+$/, "")'
        self.assertIn(normalization, self.voice_qml)
        self.assertNotIn(normalization, self.device_qml)


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class SelectionComboBoxBehaviorTests(unittest.TestCase):
    def test_recommendation_decorates_only_a_real_recommended_index(self):
        import subprocess

        env = dict(os.environ)
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-c", QT_TEST_BOOTSTRAP + _SELECTION_COMBO_STATE_PROBE_SCRIPT],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"selection combo probe failed: {result.stderr}",
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(data["empty"], "")
        self.assertEqual(data["ordinary"], "Speakers")
        self.assertEqual(data["recommended"], "（推荐） CABLE Input")
        self.assertEqual(data["bold_initial"], [True, False])
        self.assertEqual(data["bold_after_move"], [False, True])


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class ApplicationExitIntegrationTests(unittest.TestCase):
    def test_full_exit_closes_the_real_hidden_qml_window(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            env["LOCALAPPDATA"] = tmpdir
            env["RC003_DISABLE_LIVE_INPUT"] = "1"
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _APPLICATION_EXIT_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        self.assertEqual(
            result.returncode,
            0,
            f"application exit probe failed: {result.stderr}",
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(data["result"], 0)
        self.assertLess(data["elapsed"], 5.0)

    def test_default_window_close_hides_to_the_notification_area(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            env["LOCALAPPDATA"] = tmpdir
            env["RC003_DISABLE_LIVE_INPUT"] = "1"
            env["RC003_EXIT_PROBE_ACTION"] = "window_close_hide"
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _APPLICATION_EXIT_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        self.assertEqual(
            result.returncode,
            0,
            f"window close probe failed: {result.stderr}",
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(data["action"], "window_close_hide")
        self.assertEqual(data["result"], 0)
        self.assertFalse(data["visible_after_close"])
        self.assertGreater(data["elapsed"], 0.25)
        self.assertLess(data["elapsed"], 5.0)

    def test_explicit_quit_window_close_runs_the_full_exit_path(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            env["LOCALAPPDATA"] = tmpdir
            env["RC003_DISABLE_LIVE_INPUT"] = "1"
            env["RC003_EXIT_PROBE_ACTION"] = "window_close_quit"
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _APPLICATION_EXIT_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        self.assertEqual(
            result.returncode,
            0,
            f"window close probe failed: {result.stderr}",
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(data["action"], "window_close_quit")
        self.assertEqual(data["result"], 0)
        self.assertLess(data["elapsed"], 5.0)

    def test_mixed_mapping_and_endpoint_draft_keeps_the_exit_prompt(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            env["LOCALAPPDATA"] = tmpdir
            env["RC003_DISABLE_LIVE_INPUT"] = "1"
            env["RC003_EXIT_PROBE_ACTION"] = "window_close_quit_mixed_dirty"
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _APPLICATION_EXIT_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        self.assertEqual(
            result.returncode,
            0,
            f"mixed-dirty close probe failed: {result.stderr}",
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(data["action"], "window_close_quit_mixed_dirty")
        self.assertTrue(data["visible_after_close"])
        self.assertTrue(data["unsaved_dialog"])
        self.assertEqual(data["saved_endpoint_name"], "")
        self.assertEqual(data["result"], 0)

    def test_window_hides_while_a_running_bridge_stops(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            env["LOCALAPPDATA"] = tmpdir
            env["RC003_DISABLE_LIVE_INPUT"] = "1"
            env["RC003_EXIT_PROBE_ACTION"] = "window_close_quit_running_bridge"
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _APPLICATION_EXIT_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        self.assertEqual(
            result.returncode,
            0,
            f"running-bridge close probe failed: {result.stderr}",
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(data["action"], "window_close_quit_running_bridge")
        self.assertFalse(data["visible_during_cleanup"])
        self.assertGreater(data["elapsed"], 0.5)
        self.assertLess(data["elapsed"], 5.0)


_PLAYBACK_UNMUTE_SCROLL_PROBE_SCRIPT = r"""
import json
import os

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from motedeck import qt_settings_app as m


def find_child(root, name, visited=None):
    # QObject and visual child edges overlap. Visit each object only once
    # per lookup, rather than repeatedly traversing shared QML subtrees.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = find_child(child, name, visited)
        if found is not None:
            return found
    return None


def render(window, app, count=8):
    image = None
    for _ in range(count):
        image = window.grabWindow()
        app.processEvents()
    return image


def bounds(item):
    origin = item.mapToScene(QPointF(0, 0))
    width = float(item.property("width"))
    height = float(item.property("height"))
    return {
        "visible": bool(item.property("visible")),
        "x": float(origin.x()),
        "y": float(origin.y()),
        "width": width,
        "height": height,
        "right": float(origin.x()) + width,
        "bottom": float(origin.y()) + height,
    }


def fully_inside(item_box, view_box):
    return (
        item_box["visible"]
        and item_box["width"] > 0
        and item_box["height"] > 0
        and item_box["x"] >= view_box["x"] - 1
        and item_box["right"] <= view_box["right"] + 1
        and item_box["y"] >= view_box["y"] - 1
        and item_box["bottom"] <= view_box["bottom"] + 1
    )


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle(os.environ.get("PROBE_STYLE", "Basic"))
app = QGuiApplication.instance() or QGuiApplication([])
m.single_instance.bridge_instance_running = lambda: False
m.windows_diagnostics.run_diagnostics = lambda **_kwargs: (
    m.windows_diagnostics.DiagnosticsReport(checks=())
)
m.audio_output.enumerate_output_endpoints = lambda: [
    m.audio_output.AudioEndpoint(
        name="CABLE Input (VB-Audio Virtual Cable)", host_api="Windows WASAPI"
    ),
]
config_path = m.config.config_path()
settings = m.config.load_config(config_path)
settings["playback_unmute_on_voice"] = False
m.config.save_config(config_path, settings)
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(controller, m.config.config_root())
qmlRegisterSingletonInstance(
    SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller
)
qmlRegisterSingletonInstance(
    ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model
)
qmlRegisterSingletonInstance(
    DiagnosticsController,
    "OvbRc003Settings",
    1,
    0,
    "DiagnosticsController",
    diagnostics_controller,
)
engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
warnings = []
engine.warnings.connect(lambda values: warnings.extend(values))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
window.setWidth(int(os.environ["PROBE_WIDTH"]))
window.setHeight(int(os.environ["PROBE_HEIGHT"]))
window.show()
render(window, app)
tab_bar = find_child(window, "tabBar")
assert tab_bar is not None
tab_bar.setProperty("currentIndex", 2)
render(window, app)

scroll = find_child(window, "voiceScroll")
switch = find_child(window, "playbackUnmuteOnVoiceSwitch")
row = find_child(window, "playbackUnmuteOnVoiceRow")
end = find_child(window, "voiceBottomSpacer")
assert scroll is not None and switch is not None and row is not None and end is not None
flick = scroll.property("contentItem")
assert flick is not None
page = scroll.parent()
forced_page_height = os.environ.get("PROBE_VOICE_PAGE_HEIGHT", "")
if forced_page_height:
    page.setProperty("height", int(forced_page_height))
    render(window, app)

def scroll_to(item):
    item_box = bounds(item)
    view_box = bounds(scroll)
    content_y = item_box["y"] - view_box["y"] + float(flick.property("contentY"))
    view_height = float(flick.property("height"))
    content_height = float(flick.property("contentHeight"))
    max_y = max(0.0, content_height - view_height)
    target = min(max(0.0, content_y - 8.0), max_y)
    flick.setProperty("contentY", target)
    render(window, app)
    return float(flick.property("contentY"))

flick.setProperty("contentY", 0)
render(window, app)
before_switch = bounds(switch)
before_view = bounds(scroll)
bottom_applied = scroll_to(end)
end_box = bounds(end)
end_view = bounds(scroll)
switch_applied = scroll_to(row)
after_switch = bounds(switch)
after_row = bounds(row)
after_view = bounds(scroll)

screenshot = ""
screenshot_dir = os.environ.get("PROBE_SCREENSHOT_DIR", "")
if screenshot_dir:
    os.makedirs(screenshot_dir, exist_ok=True)
    screenshot = os.path.join(
        screenshot_dir,
        "playback-unmute-switch-offscreen-not-a-device-"
        f"{int(window.property('width'))}x{int(window.property('height'))}.png",
    )
    render(window, app, 2).save(screenshot)

def click(item):
    box = bounds(item)
    assert box["visible"] and item.property("enabled"), item.objectName()
    point = QPoint(round(box["x"] + box["width"] / 2), round(box["y"] + box["height"] / 2))
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    render(window, app)


manage = find_child(window, "managePlaybackUnmuteAppsButton")
assert fully_inside(bounds(manage), after_view)
click(manage)
dialog = find_child(window, "playbackUnmuteAppsDialog")
assert dialog.property("visible")
field = find_child(window, "playbackUnmuteProcessField")
field.setProperty("text", " NB4 QA Player.EXE ")
render(window, app)
click(find_child(window, "addPlaybackUnmuteProcessButton"))
saved = m.config.load_config(config_path)
assert saved["playback_unmute_custom_processes"] == ["nb4 qa player.exe"]
assert saved["playback_unmute_on_voice"] is False
assert field.property("text") == ""

field.setProperty("text", "*.exe")
render(window, app)
click(find_child(window, "addPlaybackUnmuteProcessButton"))
assert "进程文件名" in find_child(window, "playbackUnmuteAppsStatus").property("text")
assert m.config.load_config(config_path)["playback_unmute_custom_processes"] == ["nb4 qa player.exe"]

click(find_child(window, "removePlaybackUnmuteProcessButton-nb4 qa player.exe"))
assert m.config.load_config(config_path)["playback_unmute_custom_processes"] == []
assert find_child(window, "playbackUnmuteAppsStatus").property("text") == "白名单已保存。"
click(find_child(window, "playbackUnmuteAppsCloseButton"))
assert not dialog.property("visible")

result = {
    "render": "qt-offscreen-not-a-physical-device",
    "style": os.environ.get("PROBE_STYLE", "Basic"),
    "width": float(window.property("width")),
    "height": float(window.property("height")),
    "warnings": [warning.toString() for warning in warnings],
    "clip": bool(scroll.property("clip")),
    "compact_voice_layout": bool(page.property("compactVoiceLayout")),
    "checked": bool(switch.property("checked")),
    "content_height": float(flick.property("contentHeight")),
    "viewport_height": float(flick.property("height")),
    "started_outside": not fully_inside(before_switch, before_view),
    "switch_inside_after_scroll": fully_inside(after_switch, after_view),
    "row_inside_after_scroll": fully_inside(after_row, after_view),
    "switch_content_y": switch_applied,
    "end_content_y": bottom_applied,
    "end_inside_when_scrolled_to_bottom": fully_inside(end_box, end_view)
    or end_box["bottom"] <= end_view["bottom"] + 1,
    "screenshot": screenshot,
}
controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps(result))
"""

class LayoutProbeTraversalTests(unittest.TestCase):
    def test_layout_index_reuses_walk_and_refreshes_dynamic_objects(self):
        import ast
        tree = ast.parse(_THREE_PAGE_LAYOUT_PROBE_SCRIPT)
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in ("_index_items", "lookup")]
        namespace = {"_NAMED_ITEMS": None}
        exec(compile(ast.Module(body=functions, type_ignores=[]),
                     "<layout-index>", "exec"), namespace)

        class Node:
            def __init__(self, name, children=()):
                self.name, self.nodes, self.visits = name, list(children), 0
            def objectName(self):
                return self.name
            def children(self):
                self.visits += 1
                return self.nodes
            def childItems(self):
                return self.nodes

        first, duplicate = Node("target"), Node("target")
        root = Node("root", (first, duplicate))
        first.nodes = [root]  # Cycles and duplicate ownership edges are bounded.
        lookup = namespace["lookup"]
        self.assertIs(lookup(root, "target"), first)
        for _ in range(100):
            self.assertIs(lookup(root, "target"), first)
            self.assertIsNone(lookup(root, "missing"))
        self.assertEqual(root.visits, 1)
        self.assertEqual(first.visits, 1)
        dynamic = Node("dialog")
        root.nodes.append(dynamic)
        namespace["_index_items"](root)
        self.assertIs(lookup(root, "dialog"), dynamic)
        self.assertEqual(root.visits, 2)

    def test_shared_qobject_and_visual_subtrees_are_visited_once(self):
        import ast

        class Node:
            def __init__(self, name, children=(), visual=()):
                self.name, self.owned, self.visual = name, children, visual
                self.visits = 0

            def objectName(self):
                return self.name

            def children(self):
                self.visits += 1
                return list(self.owned)

            def childItems(self):
                return list(self.visual)

        probes = (
            ("layout", _THREE_PAGE_LAYOUT_PROBE_SCRIPT, "find_child"),
            ("private_about_dialog", _PRIVATE_ABOUT_DIALOG_PROBE_SCRIPT, "find_child"),
            ("_rc003_only_device_page_probe_script", _RC003_ONLY_DEVICE_PAGE_PROBE_SCRIPT, "find_child"),
            ("_settings_shell_layout_probe_script", _SETTINGS_SHELL_LAYOUT_PROBE_SCRIPT, "find_child"),
            ("_tab_focus_scroll_probe_script", _TAB_FOCUS_SCROLL_PROBE_SCRIPT, "find_child"),
            ("_playback_unmute_scroll_probe_script", _PLAYBACK_UNMUTE_SCROLL_PROBE_SCRIPT, "find_child"),
            ("auto_save", _DIRECT_AUTO_SAVE_PROBE_SCRIPT, "_find_child_by_object_name"),
            ("contrast", _CONTRAST_PROBE_SCRIPT, "_find"),
            ("mapping_board", _MAPPING_CARD_BOARD_PROBE_SCRIPT, "_find"),
        )
        for label, script, function_name in probes:
            with self.subTest(probe=label):
                tree = ast.parse(script)
                function = next(node for node in tree.body
                                if isinstance(node, ast.FunctionDef) and node.name == function_name)
                namespace = {}
                exec(compile(ast.Module(body=[function], type_ignores=[]),
                             "<probe-lookup>", "exec"), namespace)
                shared = Node("shared")
                left = Node("left", (shared,))
                right = Node("right", visual=(shared,))
                target = Node("target")
                root = Node("root", (left, right), (left, target))
                shared.visual = (root,)  # Cross-edge cycles must remain bounded.
                lookup = namespace[function_name]
                self.assertIs(lookup(root, "target"), target)
                self.assertEqual(shared.visits, 1)
                self.assertIsNone(lookup(root, "missing"))
                self.assertEqual(shared.visits, 2)  # Fresh visited set per lookup.


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class OffscreenQmlLoadTests(unittest.TestCase):
    """Loads the REAL qml/main.qml (not a stand-in snippet), in an isolated
    subprocess (see ``_QML_LOAD_PROBE_SCRIPT`` above), and fails the test on
    ANY QML warning - this is the same check this task's own screenshot
    step relies on, so a future change that breaks the singleton wiring (see
    qt_settings_app.py and main.qml's module docstrings for the exact Qt
    Quick Controls internal-property-name collision this works around)
    fails fast in CI instead of only being noticed visually.
    """

    def test_paired_disconnected_hint_renders_without_covering_reconnect(self):
        import json
        import subprocess
        prefix = _RC003_ONLY_DEVICE_PAGE_PROBE_SCRIPT.split("window.setWidth(640)", 1)[0]
        # The offscreen platform does not discover Windows system fonts itself.
        prefix = prefix.replace('model = ButtonMappingModel()', '''
from PySide6.QtGui import QFontDatabase
for font_name in ("segoeui.ttf", "msyh.ttc"):
    font_path = os.path.join(os.environ.get("WINDIR", ""), "Fonts", font_name)
    if os.path.isfile(font_path):
        QFontDatabase.addApplicationFont(font_path)
model = ButtonMappingModel()
''')
        script = prefix + r'''
from motedeck.bluetooth_connection_diagnostics import BluetoothConnectionObservation
for name in ("bridgeStatusRefreshTimer", "bridgeLaunchPollTimer"):
    timer = find_child(window, name)
    if timer is not None:
        timer.setProperty("running", False)
window.setWidth(1160)
window.setHeight(680)
window.show()
for _ in range(4):
    window.grabWindow()
    app.processEvents()
m.single_instance.bridge_instance_running = lambda: True
m.bridge_launcher.in_process_bridge_running = lambda: True
diagnostics_controller._is_refreshing = False
diagnostics_controller._check_rows = [dict(checkId="ble_candidate", status="pass", detail="", resultCode="ready")]
diagnostics_controller.checkResultsChanged.emit()
controller._set_bridge_running(True)
controller._set_bridge_launch_phase("waiting")
controller._set_bridge_reconnect_available(True)
controller._set_bridge_restart_recommended(False)
controller._set_bridge_connected(False)
controller._set_bridge_connection_state("retry_wait")
status = m.bridge_runtime_status.publish_status(m.config.config_root(), m.bridge_runtime_status.BridgeConnectionState.RETRY_WAIT,
    identity=controller._current_runtime_identity,
    raw_input_state="ready", hid_tap_state="ready", voice_key_physicalizer_state="ready",
    bluetooth_connection=BluetoothConnectionObservation(True, False, "unreachable", "voice_service"))
controller._set_bridge_input_states(status)
for _ in range(10):
    window.grabWindow()
    app.processEvents()
description = find_child(window, "remoteServiceRow_descriptionLabel")
action = find_child(window, "bridgeActionButton")
tile = find_child(window, "remoteServiceRow")
description_origin = description.mapToScene(QPointF(0, 0))
action_origin = action.mapToScene(QPointF(0, 0))
tile_origin = tile.mapToScene(QPointF(0, 0))
result = dict(text=description.property("text"), controller_text=controller.bluetoothConnectionText,
    action_visible=action.isVisible(),
    description_bottom=description_origin.y()+description.height(), action_top=action_origin.y(),
    action_bottom=action_origin.y()+action.height(), tile_bottom=tile_origin.y()+tile.height())
if os.environ.get("BLUETOOTH_HINT_SCREENSHOT"):
    window.grabWindow().save(os.environ["BLUETOOTH_HINT_SCREENSHOT"])
assert controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps(result, ensure_ascii=False))
'''
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=tmp,
                       RC003_DISABLE_LIVE_INPUT="1", PYTHONIOENCODING="utf-8")
            result = subprocess.run([sys.executable, "-c", QT_TEST_BOOTSTRAP + script],
                                    env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertIn("已在本机配对，但当前未连接本机", data["text"], data)
        self.assertIn("若它正连接其他电脑", data["text"])
        self.assertTrue(data["action_visible"])
        self.assertLessEqual(data["description_bottom"], data["action_top"] + 0.5)
        self.assertLessEqual(data["action_bottom"], data["tile_bottom"] + 0.5)

    def test_main_qml_loads_with_zero_warnings_and_a_reasonable_window_size(self):
        import json
        import subprocess

        env = dict(os.environ)
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        env["LOCALAPPDATA"] = tempfile.mkdtemp()
        result = subprocess.run(
            [sys.executable, "-c", QT_TEST_BOOTSTRAP + _QML_LOAD_PROBE_SCRIPT],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            result.returncode, 0, f"QML load probe subprocess failed: {result.stderr}"
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])

        self.assertEqual(data["root_count"], 1, "main.qml failed to instantiate")
        self.assertEqual(
            data["warnings"], [], "main.qml produced QML warnings/errors during load"
        )
        self.assertEqual(data["width"], 1160)
        self.assertEqual(data["height"], 680)
        self.assertTrue(data["maximized_by_button"])
        self.assertTrue(data["restored_by_button"])
        self.assertEqual(
            data["title"],
            qt_settings_app.product_identity.DISPLAY_NAME,
        )
        self.assertFalse(data["initial_settings_dirty"])
        self.assertFalse(data["retired_finish_tap_control_exists"])
        self.assertFalse(data["voice_hotkey_recording"])
        self.assertEqual(
            data["hotkey_before_stop_completed"],
            data["hotkey_before_capture"],
        )
        self.assertTrue(data["dialog_opened"])
        self.assertTrue(data["dialog_visible_before_stop_completed"])
        self.assertEqual(data["pending_before_stop_completed"], "ctrl+shift+f8")
        self.assertFalse(data["dialog_visible_after_stop_completed"])
        self.assertEqual(data["saved_voice_hotkey"], "ctrl+shift+f8")
        self.assertIn("语音设置已自动保存", data["voice_save_status"])
        self.assertFalse(data["voice_feedback_on_device"])
        self.assertTrue(data["voice_feedback_on_voice"])
        self.assertTrue(data["mapping_dirty_on_buttons"])
        self.assertFalse(data["mapping_dirty_on_voice"])
        self.assertTrue(data["hidden_before_restore"])
        self.assertTrue(data["restored_by_request"])
        self.assertTrue(data["hidden_after_second_close"])

    def test_private_about_dialog_fits_and_log_dialog_restores_focus(self):
        import json
        import subprocess

        for width, height in ((880, 660), (1024, 720)):
            with self.subTest(width=width, height=height), tempfile.TemporaryDirectory() as tmpdir:
                env = dict(os.environ)
                env.setdefault("QT_QPA_PLATFORM", "offscreen")
                env["LOCALAPPDATA"] = tmpdir
                env["RC003_DISABLE_LIVE_INPUT"] = "1"
                env["PROBE_WIDTH"] = str(width)
                env["PROBE_HEIGHT"] = str(height)
                env["PYTHONIOENCODING"] = "utf-8"
                result = subprocess.run(
                    [sys.executable, "-c", QT_TEST_BOOTSTRAP + _PRIVATE_ABOUT_DIALOG_PROBE_SCRIPT],
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=60,
                )

                self.assertEqual(
                    result.returncode,
                    0,
                    f"private dialog probe failed at {width}x{height}: "
                    f"{result.stdout}\n{result.stderr}",
                )
                data = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual(data["warnings"], [])
                self.assertEqual(
                    (data["window"]["width"], data["window"]["height"]),
                    (width, height),
                )
                self.assertTrue(data["tab_forward"])
                self.assertTrue(data["tab_backward"])
                self.assertTrue(data["focus_restored"])

                dialog = data["about_geometry"]
                self.assertTrue(dialog["visible"])
                self.assertGreaterEqual(dialog["x"], -0.5)
                self.assertGreaterEqual(dialog["y"], -0.5)
                self.assertLessEqual(dialog["right"], width + 0.5)
                self.assertLessEqual(dialog["bottom"], height + 0.5)

    def test_rc003_device_and_mapping_shell_is_rendered(self):
        import json
        import subprocess

        style_results = {}
        for style in ("Basic", "FluentWinUI3"):
            with self.subTest(style=style), tempfile.TemporaryDirectory() as tmpdir:
                env = dict(os.environ)
                env.setdefault("QT_QPA_PLATFORM", "offscreen")
                env["LOCALAPPDATA"] = tmpdir
                env["PROBE_STYLE"] = style
                result = subprocess.run(
                    [sys.executable, "-c", QT_TEST_BOOTSTRAP + _RC003_ONLY_DEVICE_PAGE_PROBE_SCRIPT],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    f"RC003-only QML probe failed ({style}): {result.stderr}",
                )
                style_results[style] = json.loads(
                    result.stdout.strip().splitlines()[-1]
                )

        data = style_results["Basic"]
        self.assertEqual(
            data["device_options"],
            [device_catalog.profile_for(device_catalog.RC003_ID).display_name],
        )
        self.assertTrue(data["rc003_visible"])
        self.assertEqual(data["mapping_page_title"], "按键映射")
        self.assertTrue(data["device_rows"])
        self.assertTrue(data["voice_sections"])

        tiles = data["device_tiles"]
        # 此探针故意缩到应用最小窗口以下。正常窗口的横排由五页探针覆盖。
        for above, below in zip(tiles, tiles[1:]):
            self.assertAlmostEqual(above["width"], below["width"], delta=1.5)
            self.assertAlmostEqual(above["x"], below["x"], delta=1.5)
            self.assertLessEqual(above["bottom"], below["y"])

        cases = data["status_cases"]
        self.assertEqual(
            cases["partial_raw_ready"]["buttons"]["state"], "点击“重启服务”"
        )
        self.assertEqual(
            cases["partial_raw_ready"]["buttons"]["detail"],
            "请在“遥控器服务”中重启服务。",
        )
        self.assertEqual(cases["partial_raw_ready"]["action"]["text"], "重启服务")
        self.assertEqual(
            cases["partial_raw_ready"]["service"]["state"], "点击“重启服务”"
        )
        self.assertTrue(cases["partial_raw_ready"]["action"]["visible"])
        self.assertEqual(cases["conflict"]["buttons"]["state"], "设备识别异常")
        self.assertEqual(cases["shared_host"]["buttons"]["state"], "按键来源待区分")
        self.assertEqual(
            cases["conflict"]["buttons"]["detail"],
            "让遥控器按键在电脑上生效",
        )
        self.assertEqual(cases["conflict"]["service"]["state"], "请先处理设备")
        self.assertFalse(cases["conflict"]["action"]["visible"])
        self.assertEqual(
            cases["asleep"]["buttons"]["state"], "未连接"
        )
        self.assertEqual(
            cases["asleep"]["buttons"]["detail"],
            "让遥控器按键在电脑上生效",
        )
        self.assertEqual(
            cases["asleep"]["service"]["detail"],
            "自动连接已选遥控器，接收按键和语音",
        )
        self.assertFalse(cases["asleep"]["action"]["visible"])
        self.assertEqual(
            cases["unpaired_running"]["buttons"]["state"],
            "请先配对遥控器",
        )
        self.assertEqual(
            cases["unpaired_running"]["buttons"]["detail"],
            "让遥控器按键在电脑上生效",
        )
        self.assertFalse(cases["unpaired_running"]["action"]["visible"])
        self.assertEqual(
            cases["connected_input_wait"]["buttons"]["state"],
            "未连接",
        )
        self.assertEqual(
            cases["connected_input_wait"]["service"]["state"], "已连接"
        )
        self.assertEqual(
            cases["connected_input_wait"]["buttons"]["detail"],
            "让遥控器按键在电脑上生效",
        )
        self.assertFalse(cases["connected_input_wait"]["action"]["visible"])
        self.assertEqual(
            cases["armed_before_first_report"]["buttons"]["state"],
            "正常",
        )
        self.assertEqual(
            cases["armed_before_first_report"]["service"]["state"],
            "已连接",
        )
        self.assertFalse(
            cases["armed_before_first_report"]["action"]["visible"]
        )
        self.assertEqual(
            cases["first_hid_input_wait"]["buttons"]["state"],
            "正在恢复",
        )
        self.assertEqual(
            cases["first_hid_input_wait"]["service"]["state"],
            "正在等待连接",
        )
        self.assertFalse(cases["first_hid_input_wait"]["action"]["visible"])
        self.assertEqual(
            cases["first_hid_input_wait_connected"]["buttons"]["state"],
            "正在恢复",
        )
        self.assertEqual(
            cases["first_hid_input_wait_connected"]["service"]["state"],
            "已连接",
        )
        self.assertFalse(
            cases["first_hid_input_wait_connected"]["action"]["visible"]
        )
        self.assertEqual(
            cases["verified_hid_without_raw"]["buttons"]["state"],
            "正在恢复",
        )
        self.assertEqual(
            cases["verified_hid_without_raw"]["service"]["state"],
            "正在等待连接",
        )
        self.assertFalse(cases["verified_hid_without_raw"]["action"]["visible"])
        self.assertEqual(cases["verified_hid_without_raw"]["action"]["text"], "重新连接")
        self.assertEqual(cases["first_hid_input_wait_connected"]["buttons"]["detail"],
                         "按键设备尚未就绪，正在自动重试")
        self.assertEqual(
            cases["restart"]["service"]["state"], "点击“重启服务”"
        )
        self.assertEqual(cases["restart"]["action"]["text"], "重启服务")
        self.assertEqual(
            cases["restart"]["service"]["detail"],
            "自动连接已选遥控器，接收按键和语音",
        )
        self.assertNotEqual(
            cases["restart"]["service"]["color"],
            cases["connected_input_wait"]["service"]["color"],
        )
        self.assertEqual(
            cases["reconnect"]["service"]["detail"],
            "自动连接已选遥控器，接收按键和语音",
        )
        self.assertEqual(
            cases["reconnect"]["service"]["state"], "点击“重新连接”"
        )
        self.assertEqual(cases["reconnect"]["action"]["text"], "重新连接")
        self.assertEqual(
            cases["retry_wait"]["service"]["state"], "点击“重新连接”"
        )
        self.assertEqual(cases["retry_wait"]["action"]["text"], "重新连接")
        self.assertEqual(
            cases["connecting"]["service"]["state"], "正在连接遥控器"
        )
        self.assertFalse(cases["connecting"]["action"]["visible"])
        self.assertEqual(
            cases["voice_recovering"]["buttons"]["state"], "正在检查"
        )
        self.assertEqual(
            cases["voice_recovering"]["buttons"]["detail"],
            "让遥控器按键在电脑上生效",
        )
        self.assertEqual(cases["voice_recovering"]["service"]["state"], "已连接")
        self.assertEqual(
            cases["voice_recovering"]["service"]["detail"],
            "自动连接已选遥控器，接收按键和语音",
        )
        self.assertFalse(cases["voice_recovering"]["action"]["visible"])
        self.assertEqual(cases["hid_recovering"]["buttons"]["state"], "正在检查")
        self.assertFalse(cases["hid_recovering"]["action"]["visible"])
        self.assertEqual(
            cases["voice_failed"]["buttons"]["state"], "点击“重启服务”"
        )
        self.assertEqual(
            cases["voice_failed"]["buttons"]["detail"],
            "请在“遥控器服务”中重启服务。",
        )
        self.assertEqual(
            cases["unknown"]["service"]["state"], "正在等待连接"
        )
        self.assertEqual(
            cases["unknown"]["service"]["detail"],
            "自动连接已选遥控器，接收按键和语音",
        )
        self.assertEqual(
            cases["raw_ready_hid_wait"]["buttons"]["state"],
            "未连接",
        )
        self.assertEqual(
            cases["raw_ready_hid_wait"]["service"]["state"], "已连接"
        )
        self.assertFalse(cases["raw_ready_hid_wait"]["action"]["visible"])
        self.assertEqual(
            cases["raw_failed_hid_wait"]["buttons"]["state"],
            "点击“重启服务”",
        )
        self.assertEqual(
            cases["raw_failed_hid_wait"]["service"]["state"],
            "点击“重启服务”",
        )
        self.assertEqual(
            cases["raw_failed_hid_wait"]["action"]["text"], "重启服务"
        )
        self.assertEqual(
            cases["raw_failure"]["buttons"]["state"], "点击“重新检查”"
        )
        self.assertEqual(
            cases["raw_failure"]["buttons"]["detail"],
            "请在上方“当前设备”中重新检查。",
        )
        self.assertEqual(
            cases["raw_asleep"]["buttons"]["state"], "未连接"
        )
        self.assertEqual(
            cases["raw_asleep"]["buttons"]["detail"],
            "让遥控器按键在电脑上生效",
        )
        self.assertEqual(
            cases["raw_unpaired"]["buttons"]["state"], "未连接"
        )
        self.assertEqual(
            cases["raw_unpaired"]["buttons"]["detail"],
            "让遥控器按键在电脑上生效",
        )

        for style, style_data in style_results.items():
            with self.subTest(style=style, check="status_layout"):
                style_tiles = style_data["device_tiles"]
                for tile in style_tiles[1:]:
                    self.assertAlmostEqual(
                        tile["width"], style_tiles[0]["width"], delta=1.5
                    )
                for case in style_data["status_cases"].values():
                    for row_name in ("device", "buttons", "service"):
                        row = case[row_name]
                        self.assertIsInstance(row["state"], str)
                        self.assertGreater(len(row["detail"]), 0)

    def test_device_mouse_switch_and_sidebar_battery_in_both_themes(self):
        import subprocess

        setup, _separator, _rest = _THREE_PAGE_LAYOUT_PROBE_SCRIPT.partition(
            '\ntab_bar = find_child(window, "tabBar")'
        )
        probe = r"""
from dataclasses import replace
from unittest.mock import patch
import time
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest

# Start the language-switch check from Chinese on every Windows locale.
engine.setUiLanguage("zh-CN")
mouse_controller._timer.stop()
switch = find_child(window, "deviceMouseControlSwitch")
tile = find_child(window, "deviceMouseControlRow")
assert switch is not None and tile.isVisible()
assert bounds(window, "remoteServiceRow")["right"] < bounds(window, "deviceMouseControlRow")["x"]
point = switch.mapToScene(QPointF(switch.width() / 2, switch.height() / 2)).toPoint()

def publish(state, routing_active):
    mouse_controller._view = replace(mouse_controller._view, state=state)
    mouse_controller._routing_active = routing_active
    mouse_controller.changed.emit()
    app.processEvents()

with patch.object(mouse_controller._service, "request_start") as start, \
        patch.object(mouse_controller._service, "request_stop") as stop:
    assert not switch.property("checked")
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=point)
    start.assert_called_once_with()
    assert not switch.property("checked")
    publish("starting", True)
    assert not switch.property("enabled")
    publish("running", True)
    assert switch.property("enabled") and switch.property("checked")
    assert tile.property("stateText") == "运行中"
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=point)
    stop.assert_called_once_with()

    import time
    deadline = time.monotonic() + 12
    waiting = replace(mouse_controller._view, state="engine_exited", retry_at=deadline)
    with patch.object(mouse_controller._supervisor, "snapshot", return_value=waiting):
        mouse_controller.refresh()
        app.processEvents()
        assert switch.property("enabled") and switch.property("checked")
        assert tile.property("stateText") == "等待重试"
        assert "秒后自动重试" in tile.property("descriptionText")
        from motedeck.ui_translation import install_ui_translator
        translator = install_ui_translator(app, engine, qml_dir)
        previous_language = engine.uiLanguage()
        engine.setUiLanguage("en")
        app.processEvents()
        assert tile.property("stateText") == "Waiting to retry"
        assert "Retrying in " in tile.property("descriptionText")
        engine.setUiLanguage(previous_language)
        app.removeTranslator(translator)
        app.processEvents()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=point)
        assert stop.call_count == 2 and start.call_count == 1

    mouse_controller._view = replace(mouse_controller._view, retry_at=None)
    publish("no_executable", False)
    assert not switch.property("checked") and tile.property("stateText") == "未就绪"

# Pin the gauge through the public status path and ignore later bridge
# refreshes. The layout probe used to auto-refresh diagnostics, and a
# delayed status refresh would clear this 97% fixture to "—" while the
# theme loop is pumping events.
from motedeck import bridge_runtime_status
controller._refresh_bridge_status = lambda: False
controller._set_bridge_input_states(
    bridge_runtime_status.BridgeRuntimeStatus(
        schema=bridge_runtime_status.SCHEMA_VERSION,
        state=bridge_runtime_status.BridgeConnectionState.CONNECTED,
        pid=os.getpid(),
        updated_at=time.time(),
        battery_level=97,
    )
)
battery = find_child(window, "remoteBatteryGauge_percentage")
assert battery is not None

def evaluate(script):
    expression = QQmlExpression(engine.contextForObject(window), window, script)
    value, _undefined = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return value

appearance = QUrl.fromLocalFile(os.path.join(os.environ["LOCALAPPDATA"], "appearance.ini"))
evaluate("tokens.uiSettings.location = " + json.dumps(appearance.toString()))

def luminance(color):
    def linear(channel):
        return channel / 12.92 if channel < 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
    return 0.2126 * linear(color.redF()) + 0.7152 * linear(color.greenF()) + 0.0722 * linear(color.blueF())

for theme in (1, 2):
    evaluate(f"tokens.setThemeMode({theme})")
    image = render(window, app, 3)
    assert evaluate("tokens.darkMode") == (theme == 2)
    battery = find_child(window, "remoteBatteryGauge_percentage")
    assert battery is not None, theme
    assert battery.isVisible() and battery.property("text") == "97%", (
        theme,
        battery.isVisible(),
        battery.property("text"),
        controller.remoteBatteryLevel,
    )
    gauge_bounds = bounds(window, "remoteBatteryGauge")
    assert gauge_bounds["y"] > bounds(window, "settingsTabButton")["bottom"]
    assert gauge_bounds["bottom"] == bounds(window, "navigationBar")["bottom"] - 16
    sidebar = luminance(evaluate("tokens.sidebar"))
    label = bounds(window, "remoteBatteryGauge_percentage")
    scale = image.width() / window.width()
    brightest = max(
        luminance(image.pixelColor(x, y))
        for x in range(round(label["x"] * scale), round(label["right"] * scale))
        for y in range(round(label["y"] * scale), round(label["bottom"] * scale))
    )
    assert (brightest + 0.05) / (sidebar + 0.05) >= 4.5, theme

find_child(window, "tabBar").setProperty("currentIndex", 3)
render(window, app, 3)
assert find_child(window, "mousePanicButton").isVisible()
assert find_child(window, "mouseStartButton") is None
assert find_child(window, "mouseStopButton") is None

assert not warnings, [warning.toString() for warning in warnings]
# Let this offscreen subprocess join its mouse worker before it exits.
try:
    assert mouse_controller.shutdown(timeout=5.0), "mouse worker did not stop during probe cleanup"
finally:
    controller.shutdownBackgroundTasks()
    m._shutdown_diagnostics_workers()
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=tmpdir,
                       RC003_DISABLE_LIVE_INPUT="1", PROBE_STYLE="FluentWinUI3",
                       PROBE_WIDTH="1080", PROBE_HEIGHT="660")
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + setup + probe],
                env=env, capture_output=True, text=True, timeout=40,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_five_page_shell_fits_default_and_minimum_without_horizontal_overflow(self):
        import json
        import subprocess

        scenarios = (
            ("Basic", 1080, 660),
            ("FluentWinUI3", 1160, 680),
        )
        for style, width, height in scenarios:
            with self.subTest(style=style, width=width, height=height), tempfile.TemporaryDirectory() as tmpdir:
                env = dict(os.environ)
                env.setdefault("QT_QPA_PLATFORM", "offscreen")
                env["LOCALAPPDATA"] = tmpdir
                env["PROBE_STYLE"] = style
                env["PROBE_WIDTH"] = str(width)
                env["PROBE_HEIGHT"] = str(height)
                result = run_isolated_probe(
                    [sys.executable, "-c", QT_TEST_BOOTSTRAP + _THREE_PAGE_LAYOUT_PROBE_SCRIPT],
                    env=env,
                    capture_output=True,
                    text=True,
                    # This probe walks every settings page in two styles. Isolated
                    # runs already take about 50s per style, so 60s is too tight
                    # under full-suite memory pressure. Mapping probes already
                    # allow 120s.
                    timeout=120,
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    "five-page layout probe failed at "
                    f"{width}x{height}: {result.stdout}\n{result.stderr}",
                )
                data = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual(data["warnings"], [])
                self.assertEqual((data["width"], data["height"]), (width, height))
                self.assertEqual(data["mapping_index_on_press"], 1)

                shell = data["clientShell"]
                self.assertAlmostEqual(shell["x"], 0, delta=0.5)
                self.assertAlmostEqual(shell["y"], 0, delta=0.5)
                self.assertAlmostEqual(shell["width"], width, delta=0.5)
                self.assertAlmostEqual(shell["height"], height, delta=0.5)

                navigation = data["navigationBar"]
                self.assertAlmostEqual(navigation["x"], 0, delta=0.5)
                self.assertAlmostEqual(navigation["y"], 0, delta=0.5)
                self.assertAlmostEqual(navigation["width"], 168, delta=0.5)
                self.assertAlmostEqual(navigation["height"], height, delta=0.5)

                title_bar = data["titleBar"]
                self.assertAlmostEqual(title_bar["x"], 168, delta=0.5)
                self.assertAlmostEqual(title_bar["y"], 0, delta=0.5)
                self.assertAlmostEqual(title_bar["width"], width - 168, delta=0.5)
                self.assertAlmostEqual(title_bar["height"], 56, delta=0.5)

                content = data["contentArea"]
                self.assertAlmostEqual(content["x"], 168, delta=0.5)
                self.assertAlmostEqual(content["y"], 56, delta=0.5)
                self.assertAlmostEqual(content["width"], width - 168, delta=0.5)
                self.assertAlmostEqual(content["height"], height - 56, delta=0.5)

                self.assertEqual(
                    set(data["pages"]), {"device", "buttons", "voice", "mouse", "settings"}
                )
                for page_name, page in data["pages"].items():
                    page_content = page["content"]
                    self.assertTrue(page_content["visible"], page_name)
                    self.assertGreater(page_content["width"], 0, page_name)
                    self.assertGreaterEqual(
                        page_content["x"], content["x"] - 1, page_name
                    )
                    self.assertLessEqual(
                        page_content["right"], content["right"] + 1, page_name
                    )
                    for item_name, item in page["items"].items():
                        if sys.platform.startswith("linux") and item_name == "mouseExecutableField":
                            self.assertFalse(item["visible"], "Linux must not expose a Windows executable field")
                            continue
                        self.assertTrue(item["visible"], item_name)
                        self.assertGreater(item["width"], 0, item_name)
                        self.assertGreaterEqual(item["x"], content["x"] - 1, item_name)
                        self.assertLessEqual(
                            item["right"], content["right"] + 1, item_name
                        )

                device_items = data["pages"]["device"]["items"]
                self.assertLessEqual(
                    device_items["devicePageHeader"]["bottom"],
                    device_items["currentDeviceRow"]["y"] + 1,
                )
                self.assertLessEqual(
                    device_items["currentDeviceRow"]["bottom"],
                    device_items["deviceTiles"]["y"] + 1,
                )
                cards = data["device_tiles"]
                for left, right in zip(cards, cards[1:]):
                    self.assertLess(left["right"], right["x"])
                    self.assertAlmostEqual(left["y"], right["y"], delta=1)
                    self.assertAlmostEqual(left["width"], right["width"], delta=1.5)
                self.assertTrue(all(status["visible"] for status in data["device_tile_statuses"]))
                mapping_feedback = data["mapping_feedback"]
                self.assertTrue(mapping_feedback["slot"]["visible"])
                self.assertLessEqual(mapping_feedback["slot"]["bottom"], mapping_feedback["toolbar"]["y"] + 1)
                self.assertTrue(mapping_feedback["detect"]["visible"])
                self.assertTrue(mapping_feedback["import_export"]["visible"])
                voice_feedback = data["voice_feedback"]
                self.assertTrue(voice_feedback["slot"]["visible"])
                self.assertLessEqual(voice_feedback["scroll"]["bottom"], voice_feedback["slot"]["y"] + 1)
                self.assertLessEqual(voice_feedback["slot"]["bottom"], voice_feedback["meter"]["y"] + 1)
                self.assertLessEqual(voice_feedback["description"]["right"], voice_feedback["switch"]["x"] + 1)
                self.assertLessEqual(
                    voice_feedback["description"]["x"] + voice_feedback["description_ink_width"],
                    voice_feedback["switch"]["x"] + 1,
                )
                settings_items = data["pages"]["settings"]["items"]
                for first, second in (
                    ("settingsPageHeader", "runtimeLogRow"),
                    ("runtimeLogRow", "desktopBehaviorSection"),
                    ("desktopBehaviorSection", "softwareAssistSection"),
                ):
                    self.assertLessEqual(
                        settings_items[first]["bottom"],
                        settings_items[second]["y"] + 1,
                    )
                for first, second in (
                    ("desktopBehaviorSectionTitle", "launchAtLoginRow"),
                    ("launchAtLoginRow", "closeBehaviorRow"),
                    ("launchBridgeOnAppStartRow", "closeBehaviorRow"),
                    ("softwareAssistSectionTitle", "diagnosticTraceRow"),
                    ("advancedActionsRow", "vokieIntegrationRow"),
                ):
                    self.assertLessEqual(
                        settings_items[first]["bottom"],
                        settings_items[second]["y"] + 1,
                    )
                self.assertAlmostEqual(
                    settings_items["launchAtLoginRow"]["y"],
                    settings_items["launchBridgeOnAppStartRow"]["y"],
                    delta=0.5,
                )
                self.assertLessEqual(
                    settings_items["closeBehaviorRow"]["bottom"],
                    settings_items["desktopBehaviorSection"]["bottom"] + 1,
                )
                self.assertLessEqual(
                    settings_items["diagnosticTraceRow"]["bottom"],
                    settings_items["softwareAssistSection"]["bottom"] + 1,
                )

                for scroll_name in ("device_scroll", "settings_scroll"):
                    scroll = data[scroll_name]
                    self.assertTrue(scroll["box"]["clip"])
                    self.assertLessEqual(
                        scroll["end"]["bottom"], scroll["box"]["bottom"] + 1
                    )

                # 语音页：音频前置与语音键左右两栏并排。
                voice_items = data["pages"]["voice"]["items"]
                self.assertLess(
                    voice_items["audioPrerequisiteSection"]["right"],
                    voice_items["voiceKeySection"]["x"],
                )
                for section_name in ("audioPrerequisiteSection", "voiceKeySection"):
                    self.assertLessEqual(
                        voice_items[section_name]["bottom"],
                        voice_items["voiceBottomSpacer"]["y"] + 1,
                    )
                self.assertGreater(
                    voice_items["voiceBottomSpacer"]["width"],
                    voice_items["audioPrerequisiteSection"]["width"],
                )
                self.assertAlmostEqual(
                    voice_items["voiceBottomSpacer"]["width"],
                    voice_items["audioPrerequisiteSection"]["width"]
                    + voice_items["voiceKeySection"]["width"]
                    + 16,
                    delta=1.5,
                )
                for section_name, title_name in (
                    ("audioPrerequisiteSection", "audioPrerequisiteSectionTitle"),
                    ("voiceKeySection", "voiceKeySectionTitle"),
                ):
                    self.assertGreaterEqual(
                        voice_items[title_name]["y"],
                        voice_items[section_name]["y"],
                    )
                    self.assertLessEqual(
                        voice_items[title_name]["bottom"],
                        voice_items[section_name]["bottom"] + 1,
                    )
                ripple = voice_items["voiceLevelRipple"]
                self.assertLessEqual(ripple["bottom"], content["bottom"] + 1)
                self.assertGreaterEqual(ripple["bottom"], content["bottom"] - 32)
                self.assertLessEqual(ripple["right"], content["right"] + 1)

                for control_name, control in data["voice_controls"].items():
                    if sys.platform.startswith("linux") and control_name in {"installVirtualAudioButton", "testVbCableChannelButton"}:
                        self.assertFalse(control["visible"], "Windows audio installer controls must be hidden on Linux")
                        continue
                    self.assertTrue(control["visible"], control_name)
                    self.assertGreater(control["width"], 0, control_name)
                    self.assertGreaterEqual(
                        control["x"], content["x"] - 1, control_name
                    )
                    self.assertLessEqual(
                        control["right"], content["right"] + 1, control_name
                    )

                voice_scroll = data["voice_scroll"]
                self.assertTrue(voice_scroll["box"]["clip"])
                self.assertLessEqual(
                    voice_scroll["end"]["bottom"],
                    voice_scroll["box"]["bottom"] + 1,
                )

                recovery = data["voice_recovery_editor"]
                self.assertFalse(recovery["hidden_button"]["visible"])
                if sys.platform.startswith("linux"):
                    self.assertFalse(recovery["visible_button"]["visible"], "VB-CABLE recovery is Windows-only")
                else:
                    self.assertTrue(recovery["visible_button"]["visible"])

                nav = data["navigation_backgrounds"]
                previous_button = None
                for button_name in (
                    "deviceTabButton",
                    "mappingTabButton",
                    "voiceTabButton",
                    "mouseTabButton",
                    "settingsTabButton",
                ):
                    background = nav[button_name + "_background"]
                    button = nav[button_name]
                    if previous_button is not None:
                        self.assertAlmostEqual(
                            button["y"] - previous_button["bottom"], 4, delta=0.5
                        )
                        for edge in ("x", "right", "height"):
                            self.assertAlmostEqual(
                                button[edge], previous_button[edge], delta=0.5
                            )
                    for edge in ("x", "y", "right", "bottom"):
                        self.assertAlmostEqual(
                            background[edge], button[edge], delta=0.5
                        )
                    previous_button = button

    def _legacy_settings_shell_fits_supported_logical_viewports_without_horizontal_overflow(self):
        import json
        import subprocess

        # The compact default plus logical sizes corresponding to the
        # supported physical viewports and small high-DPI fallbacks.
        scenarios = (
            ("Basic", 840, 720),
            ("Basic", 1024, 720),
            ("Basic", 1093, 614),
            ("Basic", 1280, 720),
            ("Basic", 683, 480),
            ("Basic", 640, 480),
            ("FluentWinUI3", 840, 720),
            ("FluentWinUI3", 720, 464),
            ("FluentWinUI3", 683, 480),
            ("FluentWinUI3", 640, 480),
            ("FluentWinUI3", 640, 440),
        )

        for style, width, height in scenarios:
            with self.subTest(style=style, width=width, height=height), tempfile.TemporaryDirectory() as tmpdir:
                env = dict(os.environ)
                env.setdefault("QT_QPA_PLATFORM", "offscreen")
                env["LOCALAPPDATA"] = tmpdir
                env["PROBE_STYLE"] = style
                env["PROBE_WIDTH"] = str(width)
                env["PROBE_HEIGHT"] = str(height)
                result = subprocess.run(
                    [sys.executable, "-c", QT_TEST_BOOTSTRAP + _SETTINGS_SHELL_LAYOUT_PROBE_SCRIPT],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    "settings layout probe failed at "
                    f"{width}x{height}: {result.stdout}\n{result.stderr}",
                )
                data = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual(data["warnings"], [])
                self.assertEqual((data["width"], data["height"]), (width, height))
                self.assertTrue(data["initial_status_visible"])
                self.assertFalse(data["initial_status_has_status"])
                self.assertTrue(data["initial_status_text_visible"])
                self.assertEqual(
                    data["initial_status_text"],
                    "黄色或红色表示仍需处理，请按状态提示操作；需要处理的项目变为绿色后即可使用。",
                )
                self.assertEqual(
                    data["connection"]["explicit_launch_status"],
                    "AUDIT_LAUNCH_RESULT_MUST_BE_VISIBLE",
                )
                self.assertEqual(
                    data["diagnostics"]["detail_before_refresh"],
                    "AUDIT_DETAIL_FIRST",
                )
                self.assertEqual(
                    data["diagnostics"]["detail_after_refresh"],
                    "AUDIT_DETAIL_AFTER_REFRESH",
                )

                for group_name in ("navigation",):
                    for item_name, item in data[group_name].items():
                        self.assertGreater(item["width"], 0, item_name)
                        self.assertGreaterEqual(item["x"], -1, item_name)
                        self.assertLessEqual(item["right"], width + 1, item_name)

                for page_name in ("connection", "permissions", "diagnostics"):
                    page = data[page_name]
                    self.assertLessEqual(
                        page["content_width"], page["available_width"] + 1
                    )
                    for item_name, item in page["items"].items():
                        if not item["visible"]:
                            continue
                        self.assertGreater(item["width"], 0, item_name)
                        self.assertGreaterEqual(item["x"], -1, item_name)
                        self.assertLessEqual(item["right"], width + 1, item_name)

                diagnostics_items = data["diagnostics"]["items"]
                self.assertLessEqual(
                    data["diagnostics"]["content_height"],
                    data["diagnostics"]["available_height"] + 1,
                )
                for first_name, second_name, section_name in (
                    (
                        "selectCableInputButton",
                        "launchDriverSetupButton",
                        "optionalDriverSection",
                    ),
                    (
                        "openSpeechSettingsButton",
                        "diagnosticsOpenLogButton",
                        "diagnosticsFooterSection",
                    ),
                ):
                    first = diagnostics_items[first_name]
                    second = diagnostics_items[second_name]
                    section = diagnostics_items[section_name]
                    self.assertAlmostEqual(first["width"], second["width"], delta=1)
                    self.assertAlmostEqual(first["height"], second["height"], delta=1)
                    self.assertAlmostEqual(first["y"], second["y"], delta=1)
                    self.assertLess(first["right"], second["x"])
                    self.assertGreaterEqual(first["x"], section["x"])
                    self.assertLessEqual(second["right"], section["right"])

                for description_name, action_name, section_name in (
                    (
                        "optionalDriverDescription",
                        "selectCableInputButton",
                        "optionalDriverSection",
                    ),
                    (
                        "vbCableChannelDescription",
                        "testVbCableChannelButton",
                        "vbCableChannelTestSection",
                    ),
                    (
                        "diagnosticsFooterDescription",
                        "openSpeechSettingsButton",
                        "diagnosticsFooterSection",
                    ),
                ):
                    description = diagnostics_items[description_name]
                    action = diagnostics_items[action_name]
                    section = diagnostics_items[section_name]
                    self.assertGreaterEqual(description["y"], section["y"])
                    self.assertLessEqual(description["bottom"], section["bottom"] - 1)
                    self.assertLess(description["right"], action["x"])

                mapping_items = data["mapping"]["items"]
                for item_name, item in mapping_items.items():
                    if not item["visible"]:
                        continue
                    self.assertGreater(item["width"], 0, item_name)
                    self.assertGreaterEqual(item["x"], -1, item_name)
                    self.assertLessEqual(item["right"], width + 1, item_name)
                self.assertLess(
                    mapping_items["mappingActionsPanel"]["y"],
                    mapping_items["mappingList"]["y"],
                )
                self.assertLess(
                    mapping_items["mappingList"]["y"],
                    mapping_items["mappingListFrame"]["y"],
                )
                for canvas_name in ("mappingLines", "activeMappingLine"):
                    canvas = mapping_items[canvas_name]
                    board = mapping_items["mappingList"]
                    self.assertAlmostEqual(canvas["x"], board["x"], delta=1)
                    self.assertAlmostEqual(canvas["y"], board["y"], delta=1)
                    self.assertAlmostEqual(canvas["width"], board["width"], delta=1)
                    self.assertAlmostEqual(canvas["height"], board["height"], delta=1)
                self.assertLessEqual(
                    mapping_items["leftMappingCards"]["right"],
                    mapping_items["photoSidebar"]["x"],
                )
                self.assertLessEqual(
                    mapping_items["photoSidebar"]["right"],
                    mapping_items["rightMappingCards"]["x"],
                )
                connection_items = data["connection"]["items"]
                if width == 840:
                    for combo_name in ("deviceCombo", "endpointCombo"):
                        combo = connection_items[combo_name]
                        section = connection_items["rc003OutputSection"]
                        self.assertGreaterEqual(
                            combo["width"], section["width"] - 100
                        )
                        self.assertLessEqual(combo["x"] - section["x"], 90)
                        self.assertLessEqual(
                            section["right"] - combo["right"], 50
                        )
                self.assertTrue(connection_items["bridgeNotRunningWarning"]["visible"])
                self.assertIn("语音键", data["connection"]["bridge_warning"])
                self.assertNotIn(
                    "未运行",
                    data["connection"]["warning_after_external_start"],
                )
                self.assertIn(
                    "未运行",
                    data["connection"]["warning_after_external_exit"],
                )
                self.assertLessEqual(
                    connection_items["deviceSection"]["right"],
                    connection_items["rc003OutputSection"]["x"],
                )
                self.assertAlmostEqual(
                    connection_items["deviceSection"]["y"],
                    connection_items["rc003OutputSection"]["y"],
                    delta=1,
                )
                self.assertLess(
                    connection_items["deviceCombo"]["y"],
                    connection_items["endpointCombo"]["y"],
                )
                self.assertLess(
                    connection_items["endpointCombo"]["y"],
                    connection_items["bridgeSection"]["y"],
                )
                self.assertLess(
                    connection_items["bridgeSection"]["y"],
                    connection_items["connectionActionRow"]["y"],
                )
                self.assertFalse(data["connection"]["save_highlighted"])
                self.assertTrue(data["connection"]["launch_highlighted"])
                self.assertNotIn("小米蓝牙遥控器 2 Pro 已连接", data["connection"]["launch_status"])
                waiting_progress = data["connection"]["waiting_progress"]
                self.assertTrue(waiting_progress["visible"])
                self.assertTrue(waiting_progress["indicator_running"])
                self.assertIn("等待小米蓝牙遥控器 2 Pro 连接", waiting_progress["stage_text"])
                self.assertTrue(waiting_progress["elapsed_visible"])
                self.assertEqual(waiting_progress["elapsed_text"], "12 秒")
                connected_progress = data["connection"]["connected_progress"]
                self.assertTrue(connected_progress["visible"])
                self.assertFalse(connected_progress["indicator_running"])
                self.assertIn("小米蓝牙遥控器 2 Pro 已连接", connected_progress["stage_text"])

                permission_items = data["permissions"]["items"]
                self.assertTrue(permission_items["requiredPermissionsSection"]["visible"])
                self.assertTrue(data["neutral_status"]["visible"])
                self.assertEqual(data["neutral_status"]["text"], "neutral status")
                self.assertTrue(data["error_status"]["visible"])
                self.assertEqual(data["error_status"]["text"], "priority error")

    def _legacy_tab_focus_scrolls_connection_and_permissions_commands_into_view(self):
        import json
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            env["LOCALAPPDATA"] = tmpdir
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _TAB_FOCUS_SCROLL_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(
            result.returncode,
            0,
            f"Tab focus probe failed: {result.stdout}\n{result.stderr}",
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(data["warnings"], [])
        for page_name in ("connection", "permissions"):
            page = data[page_name]
            self.assertTrue(page["reached"], page_name)
            self.assertTrue(page["escaped"], page_name)
            self.assertGreaterEqual(page["content_y"], 0, page_name)
            self.assertTrue(page["target_visible"], page_name)



    def test_playback_unmute_switch_scrolls_into_a_short_voice_page(self):
        import json
        import subprocess

        # Qt offscreen on this machine, not a physical Windows display.
        # The short page height forces the new row below the clip so the
        # assertion is a real scroll, not a control that was already on screen.
        scenarios = (
            # Linux hides installer rows, so explicitly constrain both probes
            # rather than assuming a Windows-sized page must overflow.
            ("Basic", 1080, 660, "420" if sys.platform.startswith("linux") else ""),
            ("Basic", 880, 520, "420"),
        )
        screenshot_dir = os.environ.get(
            "PLAYBACK_UNMUTE_SCREENSHOT_DIR", str(Path(tempfile.gettempdir()) / "buttonpoint-qa")
        )
        for style, width, height, page_height in scenarios:
            with self.subTest(style=style, width=width, height=height), tempfile.TemporaryDirectory() as tmpdir:
                env = dict(os.environ)
                env.setdefault("QT_QPA_PLATFORM", "offscreen")
                env["LOCALAPPDATA"] = tmpdir
                env["PROBE_STYLE"] = style
                env["PROBE_WIDTH"] = str(width)
                env["PROBE_HEIGHT"] = str(height)
                env["PROBE_SCREENSHOT_DIR"] = screenshot_dir
                if page_height:
                    env["PROBE_VOICE_PAGE_HEIGHT"] = page_height
                else:
                    env.pop("PROBE_VOICE_PAGE_HEIGHT", None)
                result = subprocess.run(
                    [sys.executable, "-c", QT_TEST_BOOTSTRAP + _PLAYBACK_UNMUTE_SCROLL_PROBE_SCRIPT],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    "playback unmute scroll probe failed at "
                    f"{width}x{height}: {result.stdout}\n{result.stderr}",
                )
                data = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual(data["render"], "qt-offscreen-not-a-physical-device")
                self.assertEqual(data["warnings"], [])
                self.assertTrue(data["clip"])
                self.assertFalse(data["checked"])
                # A normal viewport may fit every row without scroll. Only
                # the deliberately clipped compact case must overflow.
                self.assertGreaterEqual(data["content_height"], data["viewport_height"])
                self.assertTrue(data["switch_inside_after_scroll"])
                self.assertTrue(data["row_inside_after_scroll"])
                self.assertTrue(data["end_inside_when_scrolled_to_bottom"])
                if page_height:
                    self.assertGreater(data["content_height"], data["viewport_height"])
                    self.assertTrue(
                        data["started_outside"],
                        "short page still showed the switch before scrolling",
                    )
                    self.assertTrue(data["compact_voice_layout"])
                    self.assertTrue(data["screenshot"])
                    self.assertTrue(os.path.isfile(data["screenshot"]))

class QmlLoadProbeCallsProductionShutdownHelperTests(unittest.TestCase):
    """XRBM-035: a source-level, PySide6-independent regression guard
    (never touches Qt, matching ``DiagnosticsShutdownOrderingTests``/
    ``OffscreenQmlLoadTests`` above) that ``_QML_LOAD_PROBE_SCRIPT`` calls
    the SAME production shutdown helper ``run_settings_window()`` calls
    right after ``app.exec()`` returns - see that function and
    ``_shutdown_diagnostics_workers()``'s own docstrings. Without this, a
    future edit could silently start relying on this module's ``atexit``
    hook alone again (the exact contract a real Windows CI crash already
    disproved), or start mocking/skipping the real BLE discovery this probe
    deliberately still exercises - defeating the whole point of this being
    a REAL fast-close race reproduction rather than a stand-in for one.
    """

    def test_probe_script_calls_the_production_shutdown_helper_before_printing_result(self):
        self.assertIn("m._shutdown_diagnostics_workers()", _QML_LOAD_PROBE_SCRIPT)
        shutdown_index = _QML_LOAD_PROBE_SCRIPT.index("m._shutdown_diagnostics_workers()")
        result_index = _QML_LOAD_PROBE_SCRIPT.index("result = {")
        print_index = _QML_LOAD_PROBE_SCRIPT.index("print(json.dumps(result))")

        self.assertLess(
            result_index,
            shutdown_index,
            "the probe must build its `result` dict from the real QML load "
            "BEFORE requesting diagnostics-worker shutdown",
        )
        self.assertLess(
            shutdown_index,
            print_index,
            "the production shutdown helper must run before the probe prints "
            "its result and exits, mirroring run_settings_window() calling "
            "it before returning",
        )

    def test_probe_script_never_mocks_or_skips_the_real_diagnostics_controller(self):
        # This probe's entire value is exercising the REAL background BLE
        # discovery a real DiagnosticsController.__init__() starts - a
        # future "just make CI green" edit replacing it with a fake/no-op
        # would silently stop testing the actual crash this task fixed.
        self.assertIn("DiagnosticsController(controller,", _QML_LOAD_PROBE_SCRIPT)
        self.assertNotIn("mock", _QML_LOAD_PROBE_SCRIPT.lower())


# Real mouse clicks and real key events via QTest, delivered through the
# ACTUAL QQmlApplicationEngine-loaded main.qml (not a Python-level call to
# setActionTextAt()) - types a custom chord into the "mic" row's visible
# ComboBox and clicks "完成" WITHOUT ever pressing Enter, then waits for the
# automatic disk write. Run in an isolated subprocess (see
# OffscreenQmlLoadTests/RenderedContrastTests
# above for the two separate same-process-multi-engine QQC2 limitations
# this sidesteps); the config file it persists to (LOCALAPPDATA, passed
# via env by the outer test) is read back by the OUTER test afterward,
# since that is real state on disk that survives the subprocess exiting.
_DIRECT_AUTO_SAVE_PROBE_SCRIPT = r"""
import hashlib
import json
import os
import sys
import time

from motedeck import qt_settings_app as m
from PySide6.QtCore import (
    QByteArray, QBuffer, QIODevice, QMetaObject, QObject, QPoint, QPointF, Qt,
)
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest


class FakeHotkeyCapture:
    start_calls = 0
    stop_calls = 0

    def __init__(self, on_captured, *, accept_injected=False, isolated=False, on_error=None):
        self.on_captured = on_captured
        self.accept_injected = accept_injected
        self.is_running = False

    def start(self):
        type(self).start_calls += 1
        self.is_running = True

    def stop(self):
        type(self).stop_calls += 1
        self.is_running = False


def _find_child_by_object_name(root, name, visited=None):
    # QObject ownership and visual edges can reach the same QML object.
    # Keep all render/interaction assertions, but visit each object once.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = _find_child_by_object_name(child, name, visited)
        if found is not None:
            return found
    return None


def _select_combo_option(window, app, combo, option_index):
    indicator_point = combo.mapToScene(
        QPointF(combo.property("width") - 8, combo.property("height") / 2)
    ).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, indicator_point)
    app.processEvents()
    assert combo.property("down"), "ComboBox popup did not open"
    QTest.keyClick(window, Qt.Key_Home)
    for _ in range(option_index):
        QTest.keyClick(window, Qt.Key_Down)
    QTest.keyClick(window, Qt.Key_Return)
    for _ in range(3):
        window.grabWindow()
        app.processEvents()


def _render(window, app, passes=10):
    image = None
    for _ in range(passes):
        image = window.grabWindow()
        app.processEvents()
    return image


def _wait_until(window, app, predicate, message, attempts=100):
    for _ in range(attempts):
        window.grabWindow()
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError(message)


def _geometry(item):
    point = item.mapToScene(QPointF(0.0, 0.0))
    return {
        "x": float(point.x()),
        "y": float(point.y()),
        "width": float(item.property("width")),
        "height": float(item.property("height")),
        "visible": bool(item.property("visible")),
    }


def _png_digest(image):
    encoded = QByteArray()
    buffer = QBuffer(encoded)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    buffer.close()
    return hashlib.sha256(bytes(encoded)).hexdigest()


def _mapping_snapshot(window, app, model, controller, screenshot_env):
    QTest.mouseMove(window, QPoint(2, 2))
    app.processEvents()
    image = _render(window, app)
    mapping = _find_child_by_object_name(window, "mappingList")
    assert mapping is not None
    origin = mapping.mapToScene(QPointF(0.0, 0.0))
    cropped = image.copy(
        int(round(origin.x())),
        int(round(origin.y())),
        int(round(mapping.property("width"))),
        int(round(mapping.property("height"))),
    )
    screenshot_path = os.environ.get(screenshot_env, "")
    if screenshot_path:
        assert cropped.save(screenshot_path)
    button_ids = (
        "power", "up", "left", "back", "home", "menu",
        "mic", "right", "ok", "down", "volume_up", "volume_down", "tv",
    )
    return {
        "mapping": _geometry(mapping),
        "cards": {
            button_id: _geometry(
                _find_child_by_object_name(window, "editMapping_" + button_id)
            )
            for button_id in button_ids
        },
        "hotspots": {
            button_id: _geometry(
                _find_child_by_object_name(window, "photoHotspot_" + button_id)
            )
            for button_id in button_ids
        },
        "canvases": {
            name: _geometry(_find_child_by_object_name(window, name))
            for name in ("mappingLines", "activeMappingLine")
        },
        "photo_frame": _geometry(
            _find_child_by_object_name(window, "photoFrame")
        ),
        "selected_button_id": controller.property("selectedButtonId"),
        "display_map": model.to_display_map(),
        "secondary_display_map": model.to_secondary_display_map(),
        "display_note_map": model.to_display_note_map(),
        "pixel_sha256": _png_digest(cropped),
    }


classes = m._load_qt_classes()
m.hotkey_capture_windows.HotkeyCapture = FakeHotkeyCapture
legacy_mapping_path = m.config.key_bindings_path(m.config.config_root())
legacy_document = m.config.load_key_bindings(legacy_mapping_path)
legacy_primary = {"kind": "key_combo", "keys": ["vk_a2", "shift"]}
legacy_secondary = {
    "double_click": {"kind": "key_combo", "keys": ["vk_11"]},
    "long_press": {"kind": "key_combo", "keys": ["vk_00"]},
}
legacy_document["bindings"]["power"] = legacy_primary
legacy_document.setdefault("secondary_bindings", {})["power"] = legacy_secondary
if os.environ.get("CLICKPILOT_TEST_REENABLE_MIC_TAP") == "1":
    legacy_document["bindings"]["mic"] = {"kind": "disabled", "keys": []}
    legacy_document["secondary_bindings"]["mic"] = {
        "long_press": {"kind": "voice_hold", "keys": []},
    }
m.config.save_key_bindings(legacy_mapping_path, legacy_document)
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle("Basic")
app = QGuiApplication.instance() or QGuiApplication([])
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(controller, m.config.config_root())
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
# Real Qt Quick Controls delegates (ListView rows in particular) only get
# their real size/instantiate their children once a real layout+render
# pass has actually run - under the offscreen platform, plain
# processEvents() calls alone are not sufficient; grabWindow() (which
# forces a real frame to be produced) interleaved with processEvents()
# reliably settles it (confirmed empirically while writing this test - a
# mapping row's ComboBox does not exist at all, and its ListView reports
# height 0, without this).
window.show()
for _ in range(10):
    window.grabWindow()
    app.processEvents()

# Switch to the "按键" tab (index 1) - the button page only exists once it
# is the active StackLayout page.
tab_bar = _find_child_by_object_name(window, "tabBar")
assert tab_bar is not None
tab_bar.setProperty("currentIndex", 1)
for _ in range(10):
    window.grabWindow()
    app.processEvents()

mapping_list = _find_child_by_object_name(window, "mappingList")
assert mapping_list is not None
assert mapping_list.property("count") == 13
assert _find_child_by_object_name(window, "toggleVoiceModeButton") is None
assert _find_child_by_object_name(window, "toggleVoiceModeHotkeyField") is None
assert _find_child_by_object_name(window, "holdVoiceModeButton") is None


def _settle(passes=4):
    for _ in range(passes):
        window.grabWindow()
        app.processEvents()


def _click_item(item, label):
    assert item is not None, label
    assert bool(item.property("visible")), label
    point = item.mapToScene(
        QPointF(item.property("width") / 2, item.property("height") / 2)
    ).toPoint()
    assert 0 <= point.x() <= window.width(), (label, point)
    assert 0 <= point.y() <= window.height(), (label, point)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    _settle(3)


def _click_object(name):
    item = _find_child_by_object_name(window, name)
    _click_item(item, name)
    return item


def _open_panel(card_name):
    card = _find_child_by_object_name(window, card_name)
    assert card is not None, card_name
    _click_item(card, card_name)
    # 右侧抽屉有滑入动画，等它停稳再点里面的东西。
    time.sleep(0.45)
    _settle()
    panel = _find_child_by_object_name(window, "actionEditorDialog")
    assert panel is not None and panel.property("visible")
    return panel


editor = _open_panel("editMapping_mic")

# 旧的三行「下拉 + 录入 + 备注」编辑区已经删掉：面板只剩手势卡片和分类列表。
assert _find_child_by_object_name(window, "actionEditorPrimaryCombo") is None
assert _find_child_by_object_name(window, "actionEditorDoubleCombo") is None
assert _find_child_by_object_name(window, "actionEditorLongCombo") is None
assert _find_child_by_object_name(window, "actionEditorGestureCard") is not None
assert editor.property("activeTrigger") == "single_click"
assert _find_child_by_object_name(window, "actionEditorValidationError") is not None
assert _find_child_by_object_name(window, "actionEditorCancelButton") is None
assert _find_child_by_object_name(window, "actionEditorSaveButton") is not None


def _click_gesture(gesture):
    names = {
        "single_click": "mappingSingleCell_editor_mic",
        "double_click": "mappingDoubleCell_editor_mic",
        "long_press": "mappingLongCell_editor_mic",
    }
    _click_object(names[gesture])
    assert editor.property("activeTrigger") == gesture, editor.property("activeTrigger")


def _open_section(title):
    # 展开一个分类；默认只展开第一组。
    _click_object("actionEditorSection_" + title)
    # 分类收起/展开有 160ms 高度过渡，等它停稳再点里面的动作项。
    time.sleep(0.25)
    _settle()


if os.environ.get("CLICKPILOT_TEST_REENABLE_MIC_TAP") == "1":
    mode_option = "actionEditorAction_语音模式切换"
    _open_section("语音")
    _click_object(mode_option)
    assert editor.property("primaryText") == "语音模式切换"
    for trigger in ("double_click", "long_press"):
        _click_gesture(trigger)
        assert _find_child_by_object_name(window, mode_option) is None, trigger
    _click_gesture("single_click")
    _click_object("actionEditorSaveButton")
    _wait_until(
        window, app, lambda: not controller.mappingDirty,
        "microphone tap mapping did not save",
    )
    saved = m.config.load_key_bindings(legacy_mapping_path)
    assert saved["bindings"]["mic"]["kind"] == "voice_mode_cycle", saved["bindings"]["mic"]
    assert saved["secondary_bindings"]["mic"]["long_press"]["kind"] == "voice_hold"
    saved_config = m.config.load_config(m.config.config_path(m.config.config_root()))
    assert m.config.voice_tap_policy(saved_config, saved).enabled
    assert controller.shutdownBackgroundTasks()
    m._shutdown_diagnostics_workers()
    raise SystemExit(0)


def _record_shortcut(text, expected):
    record_button = _click_object("actionEditorRecordButton")
    assert bool(record_button.property("enabled")), "录制按钮被锁住了"
    recorder = _find_child_by_object_name(window, "shortcutRecorderDialog")
    assert recorder is not None
    _wait_until(
        window,
        app,
        lambda: bool(recorder.property("opened")) and controller.hotkeyCaptureReady,
        "shortcut recorder did not start physical capture",
    )
    recorder_content = recorder.property("contentItem")
    manual_mode = _find_child_by_object_name(
        recorder_content, "shortcutRecorderManualModeButton")
    manual_field = _find_child_by_object_name(
        recorder_content, "shortcutRecorderManualField")
    manual_confirm = _find_child_by_object_name(
        recorder_content, "shortcutRecorderManualConfirmButton")
    assert manual_mode is not None and manual_field is not None
    assert manual_confirm is not None
    _click_item(manual_mode, "shortcutRecorderManualModeButton")
    _wait_until(
        window,
        app,
        lambda: not controller.hotkeyCaptureActive,
        "manual mode did not stop physical capture",
    )
    _click_item(manual_field, "shortcutRecorderManualField")
    for ch in text:
        QTest.keyClick(window, Qt.Key_Plus if ch == "+" else ord(ch))
        app.processEvents()
    assert str(manual_field.property("text")) == text, manual_field.property("text")
    _click_item(manual_confirm, "shortcutRecorderManualConfirmButton")
    _wait_until(
        window,
        app,
        lambda: not bool(recorder.property("visible")),
        "manual shortcut confirmation did not close the recorder",
    )
    assert editor.property("primaryText") == expected, editor.property("primaryText")


# 1) 先把语音键的单击换成一个普通预设动作，双击/长按两格才会露出来。
_open_section("按键操作")
_click_object("actionEditorAction_Escape")
assert editor.property("primaryText") == "Escape", editor.property("primaryText")
assert bool(_find_child_by_object_name(window, "mappingDoubleCell_editor_mic").property("visible"))

# 2) 用面板里的「录制单击快捷键…」录一个系统快捷键，走真实录入对话框。
_record_shortcut("win+l", "Win + L")
assert FakeHotkeyCapture.start_calls == 1
assert FakeHotkeyCapture.stop_calls == 1

# 3) 点手势卡片切到双击，再从分类列表里选动作：先写进面板草稿，
#    统一等「完成」落盘。
_click_gesture("double_click")
_click_object("actionEditorAction_Escape")
current_option = _find_child_by_object_name(window, "actionEditorAction_Escape")
current_option_label = current_option.property("contentItem")
current_option_state = {
    "highlighted": bool(current_option.property("current")),
    "font_weight": int(current_option_label.property("font").weight()),
}
assert current_option_state["highlighted"]
assert current_option_state["font_weight"] >= 600
assert editor.property("doubleText") == "Escape", editor.property("doubleText")

_click_gesture("long_press")
_click_object("actionEditorAction_回车")
assert editor.property("longText") == "回车", editor.property("longText")

# 4) 回到单击，用按键录入给出最终组合键。
_click_gesture("single_click")
_record_shortcut("ctrl+shift+[", "Ctrl + Shift + [")
assert FakeHotkeyCapture.start_calls == 2
assert FakeHotkeyCapture.stop_calls == 2

_click_item(
    _find_child_by_object_name(window, "actionEditorSaveButton"),
    "actionEditorSaveButton",
)
# 面板是滑出动画，等动画结束再判断是否真的关掉了。
_wait_until(
    window,
    app,
    lambda: not editor.property("visible"),
    "editor did not slide out after clicking 完成",
)
_wait_until(
    window,
    app,
    lambda: not controller.mappingDirty,
    "mapping edit did not auto-save after clicking 完成",
)
assert not controller.settingsDirty
assert controller.errorMessage == "", (
    f"auto-save reported a validation error: {controller.errorMessage}"
)
# 「完成」统一落盘：草稿里的双击/长按动作此刻写进模型。
assert model.to_secondary_display_map()["mic"]["double_click"] == "Escape"
assert model.to_secondary_display_map()["mic"]["long_press"] == "回车"

# 打开一条旧映射：没有改动时「完成」置灰不可点，✕ 直接关，文件不能被写坏。
legacy_saved = m.config.load_key_bindings(legacy_mapping_path)
assert legacy_saved["bindings"]["power"] == legacy_primary
assert legacy_saved["secondary_bindings"]["power"] == legacy_secondary
legacy_before = legacy_mapping_path.read_bytes()
assert model.to_display_map()["power"] == "vk_a2+shift"
editor = _open_panel("editMapping_power")
assert editor.property("validationError") == ""
legacy_save_button = _find_child_by_object_name(window, "actionEditorSaveButton")
assert legacy_save_button is not None
assert not legacy_save_button.property("enabled")
_click_item(
    _find_child_by_object_name(window, "actionEditorCloseButton"),
    "actionEditorCloseButton",
)
_wait_until(window, app, lambda: not editor.property("visible"), "legacy editor did not close")
assert not controller.mappingDirty
assert legacy_mapping_path.read_bytes() == legacy_before

add_app_button = _find_child_by_object_name(window, "addMappingAppButton")
assert add_app_button is not None
assert add_app_button.property("enabled")
assert _find_child_by_object_name(window, "mappingChip_global") is not None
assert _find_child_by_object_name(window, "comboActionEditor_up") is None

print(json.dumps({
    "current_option": current_option_state,
    "manual_capture": {
        "starts": FakeHotkeyCapture.start_calls,
        "stops": FakeHotkeyCapture.stop_calls,
    },
}))
"""


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class ButtonsPageDirectAutoSaveIntegrationTests(unittest.TestCase):
    """XRBM-030 RETRY 1 blocker 1: a REAL Qt/QML interaction test (see
    ``_DIRECT_AUTO_SAVE_PROBE_SCRIPT`` above) proving a user can change a
    gesture's action through the Logi-Options+-style side panel, record a
    custom chord, and click "完成" WITHOUT ever pressing Enter, then rely on
    automatic persistence. It also locks the redesigned editor contract: the
    top is the key card whose cells pick 单击/双击/长按, the old three-row
    combo/note grid is gone, and the action categories below assign on click.
    """

    def test_existing_disabled_mic_tap_can_be_set_to_cycle_from_the_editor(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ, LOCALAPPDATA=tmpdir, CLICKPILOT_TEST_REENABLE_MIC_TAP="1")
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _DIRECT_AUTO_SAVE_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_typed_chord_auto_saves_after_done_with_no_enter_pressed(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            env["LOCALAPPDATA"] = tmpdir
            result = subprocess.run(
                [sys.executable, "-c", QT_TEST_BOOTSTRAP + _DIRECT_AUTO_SAVE_PROBE_SCRIPT],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(
                result.returncode,
                0,
                f"direct auto-save probe subprocess failed: {result.stdout}\n{result.stderr}",
            )
            visual = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertTrue(visual["current_option"]["highlighted"])
            self.assertGreaterEqual(visual["current_option"]["font_weight"], 600)

            # The real, persisted file - read back from the SAME
            # LOCALAPPDATA the subprocess wrote to, after it has exited.
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmpdir}):
                bindings = config.load_key_bindings(
                    config.key_bindings_path(config.config_root())
                )
            action = key_mapping.ButtonAction.from_dict(bindings["bindings"]["mic"])
            self.assertEqual(action.kind, key_mapping.ActionKind.KEY_COMBO)
            self.assertEqual(action.keys, ("ctrl", "shift", "left_bracket"))
            self.assertEqual(
                visual["manual_capture"],
                {"starts": 2, "stops": 2},
            )


def _contrast_ratio(luminance_a, luminance_b):
    """WCAG 2.x contrast ratio (always >= 1.0) between two luminances."""

    lighter, darker = max(luminance_a, luminance_b), min(luminance_a, luminance_b)
    return (lighter + 0.05) / (darker + 0.05)


# Renders the REAL main.qml with the REAL "FluentWinUI3" style in a fresh,
# throwaway subprocess and prints one JSON line with the darkest-pixel
# luminance and corner-background luminance sampled inside each of three
# controls (see RenderedContrastTests below for why this must be a
# SEPARATE process rather than sharing one with the rest of this test
# file's Qt-loading tests): QQuickStyle is a process-global, set-once
# setting - once any OTHER test in this file has loaded Qt Quick Controls
# QML with "Basic" (or any other style), a later attempt to set
# "FluentWinUI3" in the SAME process either has no effect or raises
# "QQuickStyle::setStyle() must be called before loading QML that imports
# Qt Quick Controls 2." (both reproduced while writing this test).
_CONTRAST_PROBE_SCRIPT = r"""
import json
import sys

from motedeck import qt_settings_app as m
from PySide6.QtCore import QPointF, QObject


def _linearize(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(color):
    return 0.2126 * _linearize(color.red()) + 0.7152 * _linearize(color.green()) + 0.0722 * _linearize(color.blue())


def _find(root, name, visited=None):
    # QObject ownership and visual edges can reach the same QML object.
    # Keep all render/interaction assertions, but visit each object once.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = _find(child, name, visited)
        if found is not None:
            return found
    return None


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

QQuickStyle.setStyle("FluentWinUI3")
app = QGuiApplication.instance() or QGuiApplication([])
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(controller, m.config.config_root())
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
if len(engine.rootObjects()) != 1:
    print(json.dumps({"error": "main.qml failed to load"}))
    sys.exit(1)

window = engine.rootObjects()[0]
window.show()


def render():
    for _ in range(10):
        window.grabWindow()
        app.processEvents()
    return window.grabWindow()


def sample_control(results, image, object_name):
    item = _find(window, object_name)
    if item is None:
        print(json.dumps({"error": object_name + " not found"}))
        sys.exit(1)
    assert item.property("visible"), object_name + " must be visible before pixel sampling"
    margin = 3
    corner = item.mapToScene(QPointF(1, 1))
    background_luminance = _luminance(image.pixelColor(int(corner.x()), int(corner.y())))
    top_left = item.mapToScene(QPointF(margin, margin))
    width = int(item.property("width") - 2 * margin)
    height = int(item.property("height") - 2 * margin)
    x0, y0 = int(top_left.x()), int(top_left.y())
    darkest = 1.0
    for x in range(x0, x0 + width):
        for y in range(y0, y0 + height):
            luminance = _luminance(image.pixelColor(x, y))
            if luminance < darkest:
                darkest = luminance
    results[object_name] = {"background": background_luminance, "darkest": darkest}


results = {}
image = render()
sample_control(results, image, "deviceTabButton")

tab_bar = _find(window, "tabBar")
if tab_bar is None:
    print(json.dumps({"error": "tabBar not found"}))
    sys.exit(1)
tab_bar.setProperty("currentIndex", 1)
image = render()
sample_control(results, image, "restoreMappingDefaultsButton")

tab_bar.setProperty("currentIndex", 2)
image = render()
if sys.platform.startswith("linux"):
    assert not _find(window, "testVbCableChannelButton").property("visible")
    sample_control(results, image, "manageVoiceKeysButton")
else:
    sample_control(results, image, "testVbCableChannelButton")

print(json.dumps(results))
"""


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class RenderedContrastTests(unittest.TestCase):
    """XRBM-030 RETRY 1 blocker 2: renders the REAL main.qml with the REAL
    "FluentWinUI3" style (in an isolated subprocess - see
    ``_CONTRAST_PROBE_SCRIPT`` above for why) and asserts a real, measured
    WCAG contrast ratio between each sampled control's own background and
    its darkest rendered pixel - not merely "zero QML warnings" (which the
    white-on-light regression this fixes produced zero of; a rendering bug
    is not a QML error). Calibrated against the actual pre-fix regression:
    removing ``main.qml``'s explicit ``palette.*`` bindings (see that
    file's own module docstring for why they are needed) reproduces a
    measured contrast ratio of exactly 1.00 (the "text" is pixel-identical
    to the background - completely invisible) on every one of the three
    controls checked here; this test's threshold (3.0) sits far below the
    actual fixed measurement (18+) and far above the broken one (1.00), so
    it cannot pass by accident either way.
    """

    _MIN_CONTRAST_RATIO = 3.0
    _LABELS = {
        "deviceTabButton": "「设备」tab label",
        "restoreMappingDefaultsButton": "「恢复默认」button",
        ("manageVoiceKeysButton" if sys.platform.startswith("linux") else "testVbCableChannelButton"):
            ("「编辑语音键」button" if sys.platform.startswith("linux") else "「测试虚拟声卡」button"),
    }

    def test_tab_button_plain_button_and_voice_button_are_all_readable(self):
        import json
        import subprocess

        env = dict(os.environ)
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        env["LOCALAPPDATA"] = tempfile.mkdtemp()
        result = subprocess.run(
            [sys.executable, "-c", QT_TEST_BOOTSTRAP + _CONTRAST_PROBE_SCRIPT],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"contrast probe subprocess failed: {result.stdout}\n{result.stderr}",
        )
        last_line = result.stdout.strip().splitlines()[-1]
        data = json.loads(last_line)
        self.assertNotIn("error", data, data.get("error"))

        for object_name, label in self._LABELS.items():
            measurement = data[object_name]
            ratio = _contrast_ratio(measurement["background"], measurement["darkest"])
            self.assertGreaterEqual(
                ratio,
                self._MIN_CONTRAST_RATIO,
                f"{label} contrast ratio {ratio:.2f} is below "
                f"{self._MIN_CONTRAST_RATIO} - text is not reliably "
                "readable against its own background",
            )


# Proves, against the real rendered ButtonsPage, that the compact left/right
# card board remains contained, keeps three equal gesture cells, and shares
# selection with the calibrated product photo.
_MAPPING_CARD_BOARD_PROBE_SCRIPT = r"""
import json
import os

from motedeck import qt_settings_app as m, remote_layout
from PySide6.QtCore import QMetaObject, QPoint, QPointF, Qt
from PySide6.QtTest import QTest


def _find(root, name, visited=None):
    # QObject ownership and visual edges can reach the same QML object.
    # Keep all render/interaction assertions, but visit each object once.
    if visited is None:
        visited = set()
    if root in visited:
        return None
    visited.add(root)
    children = list(root.children())
    child_items = getattr(root, "childItems", None)
    if callable(child_items):
        children.extend(child for child in child_items() if child not in children)
    for child in children:
        if child.objectName() == name:
            return child
        found = _find(child, name, visited)
        if found is not None:
            return found
    return None


def _catalog(root):
    found = {}
    def walk(node, visited):
        if node in visited:
            return
        visited.add(node)
        name = node.objectName()
        if name and name not in found:
            found[name] = node
        children = list(node.children())
        child_items = getattr(node, "childItems", None)
        if callable(child_items):
            children.extend(child for child in child_items() if child not in children)
        for child in children:
            walk(child, visited)
    walk(root, set())
    return found


_NAMES = None


def _reindex(root):
    global _NAMES
    _NAMES = _catalog(root)


def _lookup(root, name):
    global _NAMES
    if _NAMES is None:
        _reindex(root)
    return _NAMES.get(name)


def _render(window, app, count=10, *, reindex=True):
    for _ in range(count):
        window.grabWindow()
        app.processEvents()
    if reindex:
        _reindex(window)


def _geometry(item):
    assert item is not None
    position = item.mapToScene(QPointF(0.0, 0.0))
    width = float(item.property("width"))
    height = float(item.property("height"))
    return {
        "x": position.x(),
        "y": position.y(),
        "width": width,
        "height": height,
        "right": position.x() + width,
        "bottom": position.y() + height,
        "visible": bool(item.property("visible")),
    }


classes = m._load_qt_classes()
QGuiApplication = classes["QGuiApplication"]
QQmlApplicationEngine = classes["QQmlApplicationEngine"]
QQuickStyle = classes["QQuickStyle"]
QUrl = classes["QUrl"]
qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
ButtonMappingModel = classes["ButtonMappingModel"]
SettingsController = classes["SettingsController"]
DiagnosticsController = classes["DiagnosticsController"]

drawer_target = os.environ.get("CLICKPILOT_TEST_DRAWER_TARGET")
if drawer_target:
    # This test is a real layout/interaction probe, not a device inventory.
    m.audio_output.enumerate_output_endpoints = lambda: []
QQuickStyle.setStyle(os.environ["RC003_TEST_STYLE"])
app = QGuiApplication.instance() or QGuiApplication([])
model = ButtonMappingModel()
controller = SettingsController(model)
diagnostics_controller = DiagnosticsController(
    controller, m.config.config_root(), auto_refresh=False
)
qmlRegisterSingletonInstance(SettingsController, "OvbRc003Settings", 1, 0, "SettingsController", controller)
qmlRegisterSingletonInstance(ButtonMappingModel, "OvbRc003Settings", 1, 0, "ButtonMappingModel", model)
qmlRegisterSingletonInstance(DiagnosticsController, "OvbRc003Settings", 1, 0, "DiagnosticsController", diagnostics_controller)

engine = QQmlApplicationEngine()
qml_dir = m._qml_directory()
engine.addImportPath(str(qml_dir))
engine.load(QUrl.fromLocalFile(str(qml_dir / "main.qml")))
assert len(engine.rootObjects()) == 1, "main.qml failed to load"
window = engine.rootObjects()[0]
window.setProperty("width", int(os.environ["RC003_TEST_VIEWPORT_WIDTH"]))
window.setProperty("height", int(os.environ["RC003_TEST_VIEWPORT_HEIGHT"]))
window.show()
_render(window, app)

# Switch to the "按键" page so all mapping-card delegates lay out.
tab_bar = _lookup(window, "tabBar")
assert tab_bar is not None
tab_bar.setProperty("currentIndex", 1)
_render(window, app)

mapping_list = _lookup(window, "mappingList")
actions_panel = _lookup(window, "mappingActionsPanel")
view_switcher = _lookup(window, "mappingAppsBar")
global_chip = _lookup(window, "mappingChip_global")
add_app_button = _lookup(window, "addMappingAppButton")
mapping_lines = _lookup(window, "mappingLines")
active_mapping_line = _lookup(window, "activeMappingLine")
left_cards = _lookup(window, "leftMappingCards")
right_cards = _lookup(window, "rightMappingCards")
photo_sidebar = _lookup(window, "photoSidebar")
photo_frame = _lookup(window, "photoFrame")
photo_image = _lookup(window, "photoImage")
assert mapping_list is not None, "mappingList not found"
assert actions_panel is not None
assert view_switcher is not None
assert global_chip is not None and add_app_button is not None
assert mapping_lines is not None and active_mapping_line is not None
assert left_cards is not None and right_cards is not None
assert photo_sidebar is not None, "photoSidebar not found"
assert photo_frame is not None and photo_frame.property("visible"), "photoFrame not visible"
assert photo_image is not None and photo_image.property("visible"), "photoImage not visible"
assert mapping_list.property("count") == 13
assert mapping_list.property("visible")
assert global_chip.property("objectName") == "mappingChip_global"
assert add_app_button.property("enabled")

for _ in range(100):
    if photo_image.property("paintedWidth") > 0 and photo_image.property("paintedHeight") > 0:
        break
    QTest.qWait(20)
    _render(window, app, 1, reindex=False)
assert photo_image.property("paintedWidth") > 0, "photo did not paint"
_reindex(window)

card_ids = (
    "power", "up", "left", "back", "home", "menu",
    "mic", "right", "ok", "down", "volume_up", "volume_down", "tv",
)
cards = {button_id: _lookup(window, "editMapping_" + button_id) for button_id in card_ids}
assert all(item is not None and item.property("visible") for item in cards.values())
if os.environ.get("CLICKPILOT_TEST_DPAD_MAPPING") == "1":
    def gesture_labels(card):
        return [
            _lookup(window, "mapping" + gesture + "PrimaryText_" + card)
            for gesture in ("Single", "Double", "Long")
        ]

    def gestures(card):
        return [label.property("text") for label in gesture_labels(card)]

    normal = {button: gestures(button) for button in ("up", "down", "left", "right")}
    controller.set_mouse_routing_active(True)
    _render(window, app)
    active = {button: gestures(button) for button in normal}
    for button in normal:
        for label in gesture_labels(button):
            assert not label.property("truncated"), (button, label.property("text"), label.width())
            assert label.property("contentHeight") <= label.height(), label.property("text")
    up_card = cards["up"]
    point = up_card.mapToScene(QPointF(up_card.width() / 2, up_card.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    _render(window, app)
    drawer_active = gestures("editor_up")
    controller.set_mouse_routing_active(False)
    _render(window, app)
    drawer_stopped = gestures("editor_up")
    stopped = {button: gestures(button) for button in normal}
    assert controller.shutdownBackgroundTasks()
    print(json.dumps({
        "normal": normal, "active": active, "stopped": stopped,
        "drawer_active": drawer_active, "drawer_stopped": drawer_stopped,
    }, ensure_ascii=False), flush=True)
    sys.exit(0)

single_key_title = _lookup(window, "mappingKeyCell_power")
assert single_key_title is not None and single_key_title.property("visible")
hotspots = {
    button_id: _lookup(window, "photoHotspot_" + button_id)
    for button_id in card_ids
}
assert all(item is not None and item.property("visible") for item in hotspots.values())
power_column_names = {
    "key": "mappingKeyCell_power",
    "single": "mappingSingleCell_power",
    "double": "mappingDoubleCell_power",
    "long": "mappingLongCell_power",
}
power_columns = {
    key: _geometry(_lookup(window, object_name))
    for key, object_name in power_column_names.items()
}
value_names = {
    "single": "mappingSinglePrimaryText_power",
    "double": "mappingDoublePrimaryText_power",
    "long": "mappingLongPrimaryText_power",
}
value_baselines = {}
value_geometries = {}
for key, object_name in value_names.items():
    item = _lookup(window, object_name)
    assert item is not None, object_name
    position = item.mapToScene(QPointF(0.0, 0.0))
    value_baselines[key] = position.y() + float(item.property("baselineOffset"))
    value_geometries[key] = _geometry(item)

if os.environ.get("CLICKPILOT_TEST_SHORT_MAPPING_VIEW") == "1":
    viewport = _lookup(window, "mappingViewport")
    footer = _lookup(window, "mappingActionsBar")
    assert viewport.property("clip")
    before = _geometry(footer)
    last = max(cards.values(), key=lambda card: _geometry(card)["bottom"])
    view = _geometry(viewport)
    assert _geometry(last)["bottom"] > view["bottom"], "fixture must need scrolling"
    viewport.setProperty("contentY", viewport.property("contentHeight") - viewport.height())
    _render(window, app)
    assert view["y"] <= _geometry(last)["y"] < _geometry(last)["bottom"] <= view["bottom"]
    assert _geometry(footer) == before
    assert view["bottom"] <= before["y"] + 1
    assert controller.shutdownBackgroundTasks()
    m._shutdown_diagnostics_workers()
    print(json.dumps({"last_card_reachable": True}))
    raise SystemExit(0)

if os.environ.get("CLICKPILOT_TEST_CARD_DELAY") == "1":
    delay = _lookup(window, "mappingDelayField_ok")
    other = _lookup(window, "mappingDelayField_up")
    assert delay is not None and delay.property("visible"), "OK card delay is missing"
    assert other is not None and other.property("visible"), "Up card delay is missing"
    assert delay.property("text") == "200"
    assert other.property("text") == "200"
    for field, card_id in ((delay, "ok"), (other, "up")):
        field_rect = _geometry(field)
        card_rect = _geometry(cards[card_id])
        assert card_rect["x"] <= field_rect["x"] < field_rect["right"] <= card_rect["right"]
        assert card_rect["y"] <= field_rect["y"] < field_rect["bottom"] <= card_rect["bottom"]
    point = delay.mapToScene(
        QPointF(delay.property("width") / 2, delay.property("height") / 2)
    ).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    _render(window, app, 2)
    assert delay.property("activeFocus"), "click did not focus the delay field"
    assert not _lookup(window, "actionEditorDialog").property("visible")
    QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
    for key in (Qt.Key_2, Qt.Key_7, Qt.Key_5):
        QTest.keyClick(window, key)
    assert delay.property("text") == "275"
    QTest.keyClick(window, Qt.Key_Return)
    _render(window, app, 2)
    assert delay.property("text") == "275"
    assert other.property("text") == "200"
    config_root = m.config.config_root()
    saved = m.config.load_config(m.config.config_path(config_root))
    assert saved["button_double_click_interval_ms"]["ok"] == 275
    assert saved["button_double_click_interval_ms"]["up"] == 200
    assert saved["double_click_interval_ms"] == 250
    reset_on_card = _lookup(window, "mappingDelayReset_ok")
    inherited_on_card = _lookup(window, "mappingDelayInherited_ok")
    assert reset_on_card.property("visible") and reset_on_card.property("enabled")
    assert reset_on_card.property("text") == "使用默认"
    assert not reset_on_card.property("font").bold()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, reset_on_card.mapToScene(
        QPointF(reset_on_card.width() / 2, reset_on_card.height() / 2)
    ).toPoint())
    _render(window, app, 3)
    assert inherited_on_card.property("visible")
    assert inherited_on_card.property("text") == "默认"
    assert not reset_on_card.property("visible")
    assert delay.property("text") == "250"
    controller.setButtonDoubleClickIntervalMs("ok", 275)
    _render(window, app, 3)

    ok_card = cards["ok"]
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, ok_card.mapToScene(
        QPointF(ok_card.property("width") / 2, ok_card.property("height") / 2)
    ).toPoint())
    QTest.qWait(450)
    _render(window, app, 4)
    editor = _lookup(window, "actionEditorDialog")
    assert editor.property("buttonId") == "ok", (
        f"OK card did not open its editor: card={_geometry(ok_card)}, "
        f"field={_geometry(delay)}, focus={delay.property('activeFocus')}, "
        f"selected={controller.property('selectedButtonId')}"
    )
    drawer_delay = _lookup(window, "actionEditorDelayField")
    assert drawer_delay.property("visible") and drawer_delay.property("text") == "275"
    reset_delay = _lookup(window, "actionEditorDelayReset")
    assert reset_delay.property("visible") and reset_delay.property("enabled")
    assert reset_delay.property("text") == "使用默认"
    assert not reset_delay.property("font").bold()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, reset_delay.mapToScene(
        QPointF(reset_delay.property("width") / 2, reset_delay.property("height") / 2)
    ).toPoint())
    _render(window, app, 3)
    assert drawer_delay.property("text") == "250"
    assert any(item.property("visible") and item.property("text") == "默认"
               for item in reset_delay.parentItem().childItems())
    assert delay.property("text") == "250"
    assert other.property("text") == "200"
    restored = m.config.load_config(m.config.config_path(config_root))
    assert "ok" not in restored["button_double_click_interval_ms"]
    assert restored["button_double_click_interval_ms"]["up"] == 200
    assert controller.shutdownBackgroundTasks()
    m._shutdown_diagnostics_workers()
    print(json.dumps({"saved_ms": 275, "inherited_ms": 250, "other_ms": 200}))
    raise SystemExit(0)

if drawer_target:
    target = drawer_target
    card = cards[target]
    click_point = card.mapToScene(
        QPointF(card.property("width") / 2.0, card.property("height") / 2.0)
    ).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, click_point)
    QTest.qWait(450)
    _render(window, app, 5)
    editor = _lookup(window, "actionEditorDialog")
    assert editor is not None and editor.property("visible")
    assert controller.property("selectedButtonId") == target
    assert editor.property("buttonId") == target
    original = editor.property("primaryText")
    editor.setProperty("primaryText", "not_a_key")

    validation = _lookup(window, "actionEditorValidationError")
    done = _lookup(window, "actionEditorSaveButton")
    close = _lookup(window, "actionEditorCloseButton")
    gesture = _lookup(window, "actionEditorGestureCard")
    delay = _lookup(window, "actionEditorDelayField")
    record = _lookup(window, "actionEditorRecordButton")
    for item in (validation, done, close, gesture, delay, record):
        assert item is not None
    def click(item):
        assert item.property("visible") and item.property("enabled")
        point = item.mapToScene(QPointF(item.property("width") / 2, item.property("height") / 2)).toPoint()
        assert 0 <= point.x() < window.width() and 0 <= point.y() < window.height()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        _render(window, app, 4)
    click(done)
    assert editor.property("visible") and editor.property("buttonId") == target
    assert editor.property("primaryText") == "not_a_key"
    assert editor.property("originalPrimaryText") == original
    assert not editor.property("syncing"), "buffered row retained syncing after invalid save"
    assert validation.property("visible")
    assert validation.property("text") == (
        "单击：不认识按键“not_a_key”，请检查键名或使用按键录入。"
    )
    assert done.property("enabled")
    positions = {name: _geometry(item) for name, item in (
        ("validation", validation), ("done", done), ("close", close),
        ("gesture", gesture), ("delay", delay), ("record", record),
    )}
    assert positions["gesture"]["bottom"] <= positions["record"]["y"] + .5
    assert positions["record"]["bottom"] <= positions["validation"]["y"] + .5
    assert positions["validation"]["bottom"] <= positions["delay"]["y"] + .5
    assert positions["validation"]["bottom"] <= positions["done"]["y"] + .5
    assert positions["close"]["bottom"] <= positions["gesture"]["y"] + .5

    controller._set_error_message("保存按键映射失败，当前配置目录有其他程序占用。请等待后重试。" * 9, 1)
    controller._set_mapping_auto_save_retry_available(True)
    _render(window, app, 5)
    retry = _lookup(window, "retryMappingAutoSaveButton")
    assert retry is not None, "page-level retry is missing while the editor is open"
    click(retry)
    assert not controller.mappingAutoSaveRetryAvailable, "the editor blocked the retry click"
    assert editor.property("visible") and editor.property("primaryText") == "not_a_key"

    click(close)
    confirm = _lookup(window, "actionEditorDiscardConfirmDialog")
    assert confirm is not None and confirm.property("visible")
    assert editor.property("visible")
    assert QMetaObject.invokeMethod(confirm, "reject", Qt.ConnectionType.DirectConnection)
    _render(window, app, 4)
    assert editor.property("visible") and editor.property("primaryText") == "not_a_key"
    click(close)
    assert QMetaObject.invokeMethod(confirm, "accept", Qt.ConnectionType.DirectConnection)
    QTest.qWait(450)
    _render(window, app, 5)
    assert not editor.property("visible"), "discard did not close drawer"
    assert card.property("actionText") == original, "discard mutated saved mapping"
    assert controller.shutdownBackgroundTasks()
    m._shutdown_diagnostics_workers()
    print(json.dumps({"target": target, "retained_saved_mapping": True}))
    raise SystemExit(0)

power_card = cards["power"]
click_point = power_card.mapToScene(
    QPointF(power_card.property("width") / 2.0, power_card.property("height") / 2.0)
).toPoint()
QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, click_point)
_render(window, app, 5)
# 编辑器现在是右侧抽屉，滑入有动画：等它停稳再取几何位置。
QTest.qWait(450)
_render(window, app, 5)

power_hotspot = _lookup(window, "photoHotspot_power")
ok_hotspot = _lookup(window, "photoHotspot_ok")
power_highlight = _lookup(window, "photoHotspotHighlight_power")
ok_highlight = _lookup(window, "photoHotspotHighlight_ok")
editor = _lookup(window, "actionEditorDialog")
assert power_hotspot is not None, "Power photo hotspot not found"
assert ok_hotspot is not None, "OK photo hotspot not found"
assert power_highlight is not None, "Power photo highlight not found"
assert ok_highlight is not None, "OK photo highlight not found"
assert editor is not None
editor_screenshot = os.environ.get("RC003_MAPPING_EDITOR_SCREENSHOT")
if editor_screenshot:
    _render(window, app, 2)
    assert window.grabWindow().save(editor_screenshot)

QTest.mouseMove(window, QPoint(2, 2))
# 面板里已经没有下拉框：直接改草稿字段再保存，验证错误提示。
editor.setProperty("primaryText", "not_a_key")
assert QMetaObject.invokeMethod(editor, "saveDraft", Qt.ConnectionType.DirectConnection)
_render(window, app, 5)
validation_error = _lookup(window, "actionEditorValidationError")
editor_save_button = _lookup(window, "actionEditorSaveButton")
assert validation_error is not None
assert editor_save_button is not None
assert validation_error.property("visible")
assert validation_error.property("text") == (
    "单击：不认识按键“not_a_key”，请检查键名或使用按键录入。"
)
assert editor_save_button.property("enabled")

power_layout = remote_layout.hotspot_for("power")
assert power_layout is not None
letterbox_x = (photo_image.property("width") - photo_image.property("paintedWidth")) / 2.0
letterbox_y = (photo_image.property("height") - photo_image.property("paintedHeight")) / 2.0
expected_power_center = photo_image.mapToScene(QPointF(
    letterbox_x + power_layout.x * photo_image.property("paintedWidth"),
    letterbox_y + power_layout.y * photo_image.property("paintedHeight"),
))
actual_power_center = power_hotspot.mapToScene(QPointF(
    power_hotspot.property("width") / 2.0,
    power_hotspot.property("height") / 2.0,
))

results_out = {
    "card_count": sum(bool(item.property("visible")) for item in cards.values()),
    "selected_after_power_click": controller.property("selectedButtonId"),
    "editor_visible": bool(editor.property("visible")),
    "editor_error": {
        "dialog": {
            "x": float(editor.property("x")),
            "y": float(editor.property("y")),
            "width": float(editor.property("width")),
            "height": float(editor.property("height")),
            "bottom": (
                float(editor.property("y")) + float(editor.property("height"))
            ),
        },
        "message": _geometry(validation_error),
        "save": _geometry(editor_save_button),
        "save_enabled": bool(editor_save_button.property("enabled")),
        "text": str(validation_error.property("text")),
    },
    "mapping_apps_bar": _geometry(view_switcher),
    "mapping_chips": {
        "global": _geometry(global_chip),
        "add": _geometry(add_app_button),
        "global_object_name": str(global_chip.property("objectName")),
        "add_text": str(add_app_button.property("text")),
        "global_active": str(controller.property("mappingEditTarget")) == "",
        "add_enabled": bool(add_app_button.property("enabled")),
    },
    "actions_panel": _geometry(actions_panel),
    "mapping_list": _geometry(mapping_list),
    "canvases": {
        "base": _geometry(mapping_lines),
        "active": _geometry(active_mapping_line),
    },
    "left_cards": _geometry(left_cards),
    "right_cards": _geometry(right_cards),
    "cards": {button_id: _geometry(item) for button_id, item in cards.items()},
    "power_columns": power_columns,
    "value_baselines": value_baselines,
    "value_geometries": value_geometries,
    "photo": {
        "sidebar": _geometry(photo_sidebar),
        "frame": _geometry(photo_frame),
        "painted_width": photo_image.property("paintedWidth"),
        "painted_height": photo_image.property("paintedHeight"),
        "power_highlight_visible": power_highlight.property("visible"),
        "ok_highlight_visible": ok_highlight.property("visible"),
        "hotspots": {
            button_id: _geometry(item)
            for button_id, item in hotspots.items()
        },
        "power_center_error_x": actual_power_center.x() - expected_power_center.x(),
        "power_center_error_y": actual_power_center.y() - expected_power_center.y(),
    },
    "viewport_width": window.property("width"),
    "viewport_height": window.property("height"),
}
controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps(results_out))
"""


@unittest.skipUnless(_HAS_PYSIDE6, _SKIP_REASON)
class ButtonsPageMappingCardTests(unittest.TestCase):
    """The compact card board, photo marker, and real editor stay connected."""

    def _run_probe(self, width=1024, height=720, style="Basic", *, drawer_target=None):
        import json
        import subprocess

        env = dict(os.environ)
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        env["LOCALAPPDATA"] = tempfile.mkdtemp()
        env["RC003_TEST_VIEWPORT_WIDTH"] = str(width)
        env["RC003_TEST_VIEWPORT_HEIGHT"] = str(height)
        env["RC003_TEST_STYLE"] = style
        if drawer_target is not None:
            env["CLICKPILOT_TEST_DRAWER_TARGET"] = drawer_target
            env["RC003_DISABLE_LIVE_INPUT"] = "1"
        else:
            env.pop("CLICKPILOT_TEST_DRAWER_TARGET", None)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", QT_TEST_BOOTSTRAP + _MAPPING_CARD_BOARD_PROBE_SCRIPT],
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"mapping card probe subprocess failed: {result.stdout}\n{result.stderr}",
        )
        if drawer_target is not None:
            self.assertNotIn("TypeError:", result.stderr)
            self.assertNotIn("ReferenceError:", result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_board_renders_all_thirteen_cards(self):
        data = self._run_probe(880, 660)
        self.assertEqual(data["card_count"], 13)
        self.assertTrue(data["actions_panel"]["visible"])
        self.assertTrue(data["canvases"]["base"]["visible"])
        self.assertTrue(data["canvases"]["active"]["visible"])

    def test_card_delay_can_be_edited_without_opening_the_drawer(self):
        with mock.patch.dict(os.environ, {
            "CLICKPILOT_TEST_CARD_DELAY": "1",
            "RC003_DISABLE_LIVE_INPUT": "1",
        }):
            data = self._run_probe(880, 660)
        self.assertEqual(data, {"saved_ms": 275, "inherited_ms": 250, "other_ms": 200})

    def test_dpad_cards_and_editor_follow_the_running_mouse_engine(self):
        with mock.patch.dict(os.environ, {
            "CLICKPILOT_TEST_DPAD_MAPPING": "1",
            "RC003_DISABLE_LIVE_INPUT": "1",
        }):
            data = self._run_probe(880, 660)
        for button, arrow in (("up", "↑"), ("down", "↓"), ("left", "←"), ("right", "→")):
            self.assertEqual(data["active"][button], ["移动指针", f"键盘 {arrow}", "连续移动"])
            self.assertEqual(data["normal"][button][0], arrow)
            self.assertEqual(data["stopped"][button], data["normal"][button])
        self.assertEqual(data["drawer_active"], data["active"]["up"])
        self.assertEqual(data["drawer_stopped"], data["normal"]["up"])

    def test_last_card_scrolls_above_the_fixed_toolbar(self):
        with mock.patch.dict(os.environ, {
            "CLICKPILOT_TEST_SHORT_MAPPING_VIEW": "1",
            "RC003_DISABLE_LIVE_INPUT": "1",
        }):
            data = self._run_probe(880, 480)
        self.assertEqual(data, {"last_card_reachable": True})

    def test_real_click_on_power_card_selects_power_and_opens_editor(self):
        data = self._run_probe(880, 660)
        self.assertEqual(
            data["selected_after_power_click"],
            "power",
            "a real QTest click on the Power card did not select Power",
        )
        self.assertTrue(data["editor_visible"])

    def test_editor_error_fits_above_buttons_in_the_minimum_window(self):
        for style in ("Basic", "FluentWinUI3"):
            with self.subTest(style=style):
                data = self._run_probe(880, 660, style)
                error = data["editor_error"]
                self.assertEqual(
                    error["text"],
                    "单击：不认识按键“not_a_key”，请检查键名或使用按键录入。",
                )
                self.assertTrue(error["save_enabled"])
                self.assertTrue(error["message"]["visible"])
                self.assertLessEqual(
                    error["message"]["bottom"],
                    error["save"]["y"],
                )
                self.assertGreaterEqual(error["dialog"]["y"], 0)
                self.assertLessEqual(
                    error["dialog"]["bottom"],
                    data["viewport_height"],
                )

    def test_selected_power_is_marked_at_its_calibrated_photo_position(self):
        data = self._run_probe(880, 660)
        self.assertTrue(data["photo"]["power_highlight_visible"])
        self.assertFalse(data["photo"]["ok_highlight_visible"])
        self.assertAlmostEqual(data["photo"]["power_center_error_x"], 0, delta=1)
        self.assertAlmostEqual(data["photo"]["power_center_error_y"], 0, delta=1)

    def test_curved_connector_routes_stay_ordered_without_overlap(self):
        data = self._run_probe(880, 660)
        cards = data["cards"]
        hotspots = data["photo"]["hotspots"]
        groups = (
            ("power", "up", "left", "back", "home", "menu"),
            ("mic", "right", "ok", "down", "volume_up", "volume_down", "tv"),
        )

        def route_for(button_id, left_side):
            card = cards[button_id]
            hotspot = hotspots[button_id]
            start_x = card["right"] if left_side else card["x"]
            start_y = card["y"] + card["height"] / 2
            end_x = hotspot["x"] + hotspot["width"] / 2
            end_y = hotspot["y"] + hotspot["height"] / 2
            span = abs(end_x - start_x)
            preferred = max(12, min(72, span * 0.56))
            radius = min(preferred, span * 0.48)
            direction = 1 if left_side else -1
            return (
                (start_x, start_y),
                (start_x + direction * radius, start_y),
                (end_x - direction * radius, end_y),
                (end_x, end_y),
            )

        def point_at(route, t):
            one_minus_t = 1 - t
            weights = (
                one_minus_t ** 3,
                3 * one_minus_t * one_minus_t * t,
                3 * one_minus_t * t * t,
                t ** 3,
            )
            return (
                sum(point[0] * weight for point, weight in zip(route, weights)),
                sum(point[1] * weight for point, weight in zip(route, weights)),
            )

        def y_at_x(route, x):
            increasing = route[-1][0] >= route[0][0]
            low = 0.0
            high = 1.0
            for _ in range(30):
                t = (low + high) / 2
                current_x = point_at(route, t)[0]
                if (current_x < x) == increasing:
                    low = t
                else:
                    high = t
            return point_at(route, (low + high) / 2)[1]

        for button_ids in groups:
            left_side = button_ids[0] == "power"
            routes = [route_for(button_id, left_side) for button_id in button_ids]
            for first_route, second_route in zip(routes, routes[1:]):
                low_x = max(
                    min(point[0] for point in first_route),
                    min(point[0] for point in second_route),
                )
                high_x = min(
                    max(point[0] for point in first_route),
                    max(point[0] for point in second_route),
                )
                self.assertLess(low_x, high_x)
                for step in range(101):
                    x = low_x + (high_x - low_x) * step / 100
                    self.assertLess(
                        y_at_x(first_route, x),
                        y_at_x(second_route, x),
                    )

        right_hotspot = hotspots["right"]
        ok_hotspot = hotspots["ok"]
        right_center = right_hotspot["y"] + right_hotspot["height"] / 2
        ok_center = ok_hotspot["y"] + ok_hotspot["height"] / 2
        self.assertAlmostEqual(right_center, ok_center, delta=1)
        self.assertNotAlmostEqual(right_hotspot["right"], ok_hotspot["right"], delta=1)
        board = data["mapping_list"]
        for canvas in data["canvases"].values():
            self.assertAlmostEqual(canvas["x"], board["x"], delta=1)
            self.assertAlmostEqual(canvas["y"], board["y"], delta=1)
            self.assertAlmostEqual(canvas["right"], board["right"], delta=1)
            self.assertAlmostEqual(canvas["bottom"], board["bottom"], delta=1)

    def test_board_fits_default_minimum_and_large_windows(self):
        viewports = (
            ("Basic", 880, 660),
            ("FluentWinUI3", 880, 660),
            ("FluentWinUI3", 1024, 720),
        )
        for style, width, height in viewports:
            data = self._run_probe(width, height, style)
            self.assertEqual(
                (data["viewport_width"], data["viewport_height"]), (width, height)
            )
            self.assertAlmostEqual(data["photo"]["sidebar"]["width"], 140, delta=0.5)
            self.assertLessEqual(data["mapping_list"]["right"], width + 1)
            self.assertLessEqual(data["actions_panel"]["right"], width + 1)
            self.assertLessEqual(
                data["mapping_apps_bar"]["bottom"], data["mapping_list"]["y"] + 1
            )
            self.assertLessEqual(data["mapping_list"]["bottom"], data["actions_panel"]["y"] + 1)
            self.assertEqual(
                data["mapping_chips"]["global_object_name"], "mappingChip_global"
            )
            self.assertEqual(data["mapping_chips"]["add_text"], "+")
            self.assertTrue(data["mapping_chips"]["global_active"])
            self.assertTrue(data["mapping_chips"]["add_enabled"])
            self.assertLessEqual(
                data["mapping_chips"]["global"]["right"],
                data["mapping_chips"]["add"]["x"] + 1,
            )
            self.assertLess(data["left_cards"]["x"], data["photo"]["sidebar"]["x"])
            self.assertLess(data["photo"]["sidebar"]["x"], data["right_cards"]["x"])
            for card_column in (data["left_cards"], data["right_cards"]):
                self.assertGreaterEqual(card_column["y"], data["mapping_list"]["y"] - 1)
                self.assertLessEqual(
                    card_column["bottom"], data["mapping_list"]["bottom"] + 1
                )
            for card in data["cards"].values():
                self.assertAlmostEqual(card["height"], 56, delta=1)
                self.assertLessEqual(card["right"], width + 1)
                self.assertLessEqual(card["bottom"], height + 1)

    def test_power_card_gesture_cells_are_equal_and_aligned(self):
        for style, width, height in (("Basic", 880, 660), ("FluentWinUI3", 1024, 720)):
            data = self._run_probe(width, height, style)
            columns = data["power_columns"]
            for left, right in (("single", "double"), ("double", "long")):
                self.assertAlmostEqual(columns[left]["width"], columns[right]["width"], delta=1)
                self.assertLessEqual(columns[left]["right"], columns[right]["x"] + 1)
            baselines = data["value_baselines"]
            self.assertAlmostEqual(baselines["single"], baselines["double"], delta=1)
            self.assertAlmostEqual(baselines["double"], baselines["long"], delta=1)
            power_card = data["cards"]["power"]
            for item in data["value_geometries"].values():
                self.assertGreaterEqual(item["y"], power_card["y"] - 1)
                self.assertLessEqual(item["bottom"], power_card["bottom"] + 1)

    def test_drawer_feedback_does_not_cover_inputs_and_discard_preserves_mapping(self):
        # Basic/minimum/left and Fluent/default/right validate both repeater
        # routes, unchanged saved mapping, and reachable controls at small size.
        for style, width, height, target in (
            ("Basic", 1080, 660, "power"),
            ("FluentWinUI3", 1160, 680, "volume_up"),
        ):
            with self.subTest(style=style, width=width, height=height, target=target):
                data = self._run_probe(width, height, style, drawer_target=target)
                self.assertEqual(data["target"], target)
                self.assertTrue(data["retained_saved_mapping"])


if __name__ == "__main__":
    unittest.main()

