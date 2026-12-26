"""Upstream 0.2.4–0.2.8 behavior regressions, adapted to ButtonPoint's package.

Tests exercise real application wiring with the existing isolated test harness;
they do not validate Windows drivers, physical input, or real audio.
"""
import asyncio
import json
import time
import unittest
from unittest import mock
from pathlib import Path
from motedeck import app as app_module
from motedeck import win32_input, voice_gesture, app_profiles, preset_switch_windows, win32_keys, config, frida_compat, key_mapping, raw_input_windows, bridge_runtime_status
from motedeck.atvv_session import AudioStarted, AudioStopped, MicButtonPressed
try:
    from .test_app_wiring import _AppWiringTestCase, DEFAULT_VOICE_TOKENS, _ManualTimer, _FakeInputOwner, _FakePresetSwitchListener, _stamp_voice_key, _stamp_voice_mode, _FakeLocalCapture, _run
except ImportError:
    from test_app_wiring import _AppWiringTestCase, DEFAULT_VOICE_TOKENS, _ManualTimer, _FakeInputOwner, _FakePresetSwitchListener, _stamp_voice_key, _stamp_voice_mode, _FakeLocalCapture, _run

class OrdinaryButtonGestureWiringTests(_AppWiringTestCase):
    def _use_recorded_repeat_timers(self):
        timers = []

        def timer_factory(delay, callback):
            timer = _ManualTimer(callback)
            timer.delay = delay
            timers.append(timer)
            return timer

        self.app._button_gestures._timer_factory = timer_factory
        self.app._button_gestures._hold_timer_factory = (
            lambda _delay, callback: _ManualTimer(callback)
        )
        self.addCleanup(self.app._button_gestures.reset)
        return timers
    def test_winuhid_direction_hold_replays_key_down_until_release(self):
        timers = self._use_recorded_repeat_timers()
        fake_backend = mock.Mock(spec=app_module.injection_backend.WinUHidBackend)
        with mock.patch.object(
            app_module.injection_backend, "backend_for", return_value=fake_backend
        ) as backend_for, mock.patch.object(
            app_module.element_navigation_control_windows,
            "route_mapped_navigation_key", return_value=False,
        ), mock.patch.object(win32_input, "send_arrow_up") as tap:
            self.app._bindings["bindings"]["up"] = key_mapping.ButtonAction(
                kind=key_mapping.ActionKind.ARROW_UP,
                inject_mode=key_mapping.INJECT_MODE_WINUHID,
            ).to_dict()
            self.app._on_button_event("up", True, event_source="hid_tap")
            # WinUHid emulates a Windows key hold, so the press delivers only a
            # key-down and never a whole click.
            backend_for.assert_called_once_with(key_mapping.INJECT_MODE_WINUHID)
            tokens = fake_backend.key_down.call_args.args[0]
            self.assertEqual(fake_backend.key_down.call_count, 1)
            self.assertEqual(fake_backend.key_repeat.call_count, 0)
            fake_backend.key_up.assert_not_called()
            tap.assert_not_called()
            # Each repeat re-sends only the key-down through key_repeat, which
            # never runs the physical-key preflight: the held key-down is this
            # process's own injection.
            timers[-1].fire()
            self.assertEqual(fake_backend.key_repeat.call_count, 1)
            self.assertEqual(fake_backend.key_repeat.call_args.args[0], tokens)
            self.assertEqual(fake_backend.key_down.call_count, 1)
            fake_backend.key_up.assert_not_called()
            tap.assert_not_called()
            # The single matching key-up is delivered only on release.
            self.app._on_button_event("up", False, event_source="hid_tap")
            fake_backend.key_up.assert_called_once_with(tokens)

    def test_interception_direction_hold_replays_key_down_until_release(self):
        timers = self._use_recorded_repeat_timers()
        fake_backend = mock.Mock(spec=app_module.injection_backend.InterceptionBackend)
        with mock.patch.object(
            app_module.injection_backend, "backend_for", return_value=fake_backend
        ) as backend_for, mock.patch.object(
            app_module.element_navigation_control_windows,
            "route_mapped_navigation_key", return_value=False,
        ), mock.patch.object(win32_input, "send_arrow_up") as tap:
            self.app._bindings["bindings"]["up"] = key_mapping.ButtonAction(
                kind=key_mapping.ActionKind.ARROW_UP,
                inject_mode=key_mapping.INJECT_MODE_INTERCEPTION,
            ).to_dict()
            self.app._on_button_event("up", True, event_source="hid_tap")
            # Interception emulates a Windows key hold, so the press delivers
            # only a key-down and never a whole click.
            backend_for.assert_called_once_with(key_mapping.INJECT_MODE_INTERCEPTION)
            tokens = fake_backend.key_down.call_args.args[0]
            self.assertEqual(fake_backend.key_down.call_count, 1)
            self.assertEqual(fake_backend.key_repeat.call_count, 0)
            fake_backend.key_up.assert_not_called()
            tap.assert_not_called()
            # Interception re-sends a down without acquiring a new tracked hold.
            timers[-1].fire()
            self.assertEqual(
                fake_backend.key_down.call_args_list,
                [mock.call(tokens), mock.call(tokens, require_tracked_hold=False)],
            )
            fake_backend.key_repeat.assert_not_called()
            fake_backend.key_tap.assert_not_called()
            fake_backend.key_up.assert_not_called()
            tap.assert_not_called()
            # The single matching key-up is delivered only on release.
            self.app._on_button_event("up", False, event_source="hid_tap")
            fake_backend.key_up.assert_called_once_with(tokens)

class VoiceMappingProductBoundaryTests(_AppWiringTestCase):
    def setUp(self):
        super().setUp()
        # 这个用例集覆盖的是"语音槽可以落在任意按键、短按锁存和长按都
        # 生效"这一整套语义——那正是模式2（本机麦克风）的行为。模式1 的
        # 收紧（只认话筒键、只支持长按）由 VoiceRemoteMicrophoneModeTests
        # 单独覆盖。
        self._use_local_microphone()

    def _use_local_microphone(self) -> None:
        refreshed = config.load_config(self.app._config_path)
        _stamp_voice_mode(
            refreshed, config.VOICE_INPUT_SOURCE_LOCAL, "测试麦克风"
        )
        # 本用例集覆盖短按锁存语义，需要关掉"短按切换模式"（默认已打开），
        # 否则话筒键短按会去轮换语音槽位而不是锁存。
        refreshed["voice_cycle_short_press"] = False
        config.save_config(self.app._config_path, refreshed)
        _stamp_voice_mode(
            self.app._config, config.VOICE_INPUT_SOURCE_LOCAL, "测试麦克风"
        )
        self.app._config["voice_cycle_short_press"] = False
        # 写盘是为了让后面 load/save 一轮的设置写入也带上模式2；但必须同步
        # 刷新 mtime 记录，否则下一次按键会触发一次"设置已变化"重载，把用例
        # 在内存里改的按键映射冲掉。
        self.app._config_mtime_ns = self.app._settings_file_mtime_ns(
            self.app._config_path
        )
        self.app._bindings_mtime_ns = self.app._settings_file_mtime_ns(
            self.app._bindings_path
        )
        # 模式2 会去打开真实录音设备；这里换成替身，用例不依赖本机声卡。
        capture_patch = mock.patch.object(
            app_module.local_microphone_windows,
            "LocalMicrophoneCapture",
            _FakeLocalCapture,
        )
        capture_patch.start()
        self.addCleanup(capture_patch.stop)

    def _save_bindings(self, bindings):
        config.save_key_bindings(self.app._bindings_path, bindings)
        self.app._reload_settings_if_changed()

    def test_mic_normal_mapping_dispatches_once_and_rejects_unsolicited_voice(self):
        # This is a tap. A busy runner can otherwise spend the entire repeat
        # delay processing the two intervening control events.
        repeats = self._use_recorded_repeat_timers()
        self.app._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ARROW_UP
        ).to_dict()
        self.app._bindings.get("secondary_bindings", {}).pop("mic", None)
        downs = []
        ups = []
        with mock.patch.object(
            win32_input,
            "send_voice_key_combo_down",
            side_effect=lambda keys: downs.append(tuple(keys)),
        ), mock.patch.object(
            win32_input,
            "send_voice_key_combo_up",
            side_effect=lambda keys: ups.append(tuple(keys)),
        ), mock.patch.object(win32_input, "send_arrow_up") as arrow:
            self.app._on_button_event("mic", True, event_source="hid_tap")
            self.app._on_control_event(MicButtonPressed())
            self.app._on_control_event(AudioStarted(session_id=1))
            self.app._on_button_event("mic", False, event_source="hid_tap")
            # A pending repeat must not produce another key after release.
            for repeat in tuple(repeats):
                repeat.fire()

        # The ordinary mapping delivers one click for the physical press and
        # never opens the voice session, so the voice hotkey is never injected -
        # only the mapped key itself is.
        arrow.assert_called_once_with()
        self.assertEqual(downs, [])
        self.assertEqual(ups, [])
        self.assertNotIn(DEFAULT_VOICE_TOKENS, downs)
        self.assertEqual(self.app._ble_session.mic_close_calls, 1)
        # The silent drop must surface as a published runtime block reason so
        # the settings UI can tell the user why holding the mic does nothing.
        self.assertEqual(
            self.app._runtime_voice_mic_blocked, "mic_ordinary_mapping"
        )

    def test_restoring_the_mic_voice_mapping_clears_the_published_block(self):
        self.app._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ARROW_UP
        ).to_dict()
        self.app._bindings.get("secondary_bindings", {}).pop("mic", None)
        with mock.patch.object(win32_input, "send_arrow_up"):
            self.app._on_button_event("mic", True, event_source="hid_tap")
            self.app._on_control_event(MicButtonPressed())
            self.app._on_control_event(AudioStarted(session_id=1))
        self.assertEqual(
            self.app._runtime_voice_mic_blocked, "mic_ordinary_mapping"
        )

        self.app._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.VOICE_HOLD
        ).to_dict()
        downs = []
        with mock.patch.object(
            win32_input,
            "send_voice_key_combo_down",
            side_effect=lambda keys: downs.append(tuple(keys)),
        ):
            self.app._on_button_event("mic", True, event_source="hid_tap")
            self.app._on_control_event(MicButtonPressed())
            self.app._on_control_event(AudioStarted(session_id=2))
            self.app._on_button_event("mic", False, event_source="hid_tap")

        self.assertEqual(self.app._runtime_voice_mic_blocked, "")
        self.assertTrue(downs)

    def test_late_audio_start_still_reaches_block_after_voice_to_ordinary_rebind(self):
        # 复现用户场景：先正常用话筒键开过一次语音会话，松手会留下
        # "忽略迟到音频开始"标记；随后话筒键改绑方向键，普通路径没人清
        # 这个标记，设备重试的 AudioStarted 会被一直吞掉，警告永远置不上位。
        clock = [100.0]
        self.app._voice_gesture = voice_gesture.VoiceGestureLatch(
            clock=lambda: clock[0]
        )
        with mock.patch.object(
            win32_input, "send_voice_key_combo_down"
        ), mock.patch.object(win32_input, "send_voice_key_combo_up"):
            self.app._on_button_event("mic", True, event_source="hid")
            clock[0] += voice_gesture.VoiceGestureLatch.DEFAULT_TAP_MAX_SECONDS + 0.01
            self.app._on_button_event("mic", False, event_source="hid")
        self.assertTrue(self.app._voice_ignore_audio_start_until_physical_down)

        self.app._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ARROW_UP
        ).to_dict()
        self.app._bindings.get("secondary_bindings", {}).pop("mic", None)
        with mock.patch.object(win32_input, "send_arrow_up") as arrow:
            self.app._on_button_event("mic", True, event_source="hid")
            self.app._on_control_event(AudioStarted(session_id=7))

        # 普通按下清掉了迟到标记，AudioStarted 到达普通映射的仲裁点：
        # 警告置位、设备被闭麦、方向键照常执行。
        self.assertTrue(arrow.called)
        self.assertEqual(
            self.app._runtime_voice_mic_blocked, "mic_ordinary_mapping"
        )
        self.assertEqual(self.app._ble_session.mic_close_calls, 1)

    def test_saving_the_mic_ordinary_mapping_raises_the_block_without_pressing(self):
        # 用户场景：话筒键绑着普通动作、一次都没按过，切到语音页胶囊不弹——
        # 警告原本只由按键事件置位。保存重载必须立刻按当前映射置上警告。
        self.assertEqual(self.app._runtime_voice_mic_blocked, "")
        bindings = config.default_key_bindings()
        bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ARROW_UP
        ).to_dict()
        bindings.get("secondary_bindings", {}).pop("mic", None)
        self._save_bindings(bindings)
        self.assertEqual(
            self.app._runtime_voice_mic_blocked, "mic_ordinary_mapping"
        )

    def test_saving_the_mic_voice_mapping_clears_a_stale_block_without_pressing(self):
        # 用户场景：话筒键绑普通动作时警告已被按键事件置上，改回语音键并
        # 保存后切到语音页胶囊还弹一下——旧警告要跟着保存重载一起清掉。
        self.app._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.ARROW_UP
        ).to_dict()
        self.app._bindings.get("secondary_bindings", {}).pop("mic", None)
        with mock.patch.object(win32_input, "send_arrow_up"):
            self.app._on_button_event("mic", True, event_source="hid_tap")
            self.app._on_control_event(MicButtonPressed())
            self.app._on_control_event(AudioStarted(session_id=1))
            self.app._on_button_event("mic", False, event_source="hid_tap")
        self.assertEqual(
            self.app._runtime_voice_mic_blocked, "mic_ordinary_mapping"
        )

        bindings = config.default_key_bindings()
        bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.VOICE_HOLD
        ).to_dict()
        self._save_bindings(bindings)
        self.assertEqual(self.app._runtime_voice_mic_blocked, "")

class InputLifecycleTests(_AppWiringTestCase):

    def test_chromecast_mode_still_switches_app_profile_presets(self):
        calls = []
        self.app._chromecast_real = True

        class Runtime:
            async def run(self):
                calls.append("chromecast")

        async def stop_preset_switching():
            calls.append("preset_stop")

        with mock.patch.object(
            self.app,
            "_create_chromecast_runtime",
            side_effect=lambda: Runtime(),
        ), mock.patch.object(
            self.app,
            "_start_preset_switching",
            side_effect=lambda: calls.append("preset_start"),
        ), mock.patch.object(
            self.app,
            "_stop_preset_switching",
            side_effect=stop_preset_switching,
        ), mock.patch.object(
            self.app,
            "_stop_input_channels",
            side_effect=lambda: calls.append("input_stop"),
        ):
            self._loop.run_until_complete(self.app.run_forever())

        # 谷歌遥控器链路不跑 RC003 输入通道，但软件方案切换必须照常启动/停止。
        self.assertEqual(calls, ["preset_start", "chromecast", "preset_stop"])

class HidTapRevertRestartTests(_AppWiringTestCase):
    def setUp(self):
        super().setUp()
        # These tests own time explicitly; never leave a real guard thread behind.
        self.app._raw_fallback_timer_factory = lambda _delay, callback: _ManualTimer(callback)


    def _arm_stale_tap_ownership(self):
        self.app._direct_hid_interception_ready = True
        self.app._direct_hid_interception_armed = True
        self.app._direct_hid_interception_armed_monotonic = (
            time.monotonic() - 30.0
        )

    def _restart_timer_factory(self, timers):
        def factory(delay, callback):
            timer = _ManualTimer(callback)
            timers.append((delay, timer))
            return timer

        return factory

    def test_raw_revert_latches_and_blocks_tap_report_rearm(self):
        self._arm_stale_tap_ownership()
        self.app._hid_report_tap = mock.Mock(
            status=frida_compat.HidTapState.READY.value,
            native_copy_interception=True,
        )
        timers = []
        self.app._hid_tap_restart_timer_factory = self._restart_timer_factory(
            timers
        )
        usage = next(
            usage
            for usage, button_id in frida_compat.TAP_USAGE_TO_BUTTON.items()
            if button_id == "up"
        )
        down_report = usage.to_bytes(2, "little") + b"\x00\x00\x00\x00"

        with mock.patch.object(self.app._button_gestures, "press") as press:
            self.app._on_raw_button_event("ok", True, "keyboard")
            # The leaking tap keeps delivering reports; while the revert latch
            # is set they must not reclaim ownership (the Mode B regression).
            self.app._on_direct_hid_report(1, down_report)
            self.app._on_direct_hid_report(1, b"\x00" * 6)

        press.assert_not_called()
        self.assertFalse(self.app._direct_hid_interception_armed)
        self.assertFalse(self.app._direct_hid_interception_ready)
        self.assertTrue(
            self.app._direct_hid_interception_reverted_pending_restart
        )
        self.assertEqual(len(timers), 1)

    def test_latch_blocks_late_tap_status_rearm(self):
        self._arm_stale_tap_ownership()
        self.app._hid_report_tap = mock.Mock(
            status=frida_compat.HidTapState.READY.value,
            native_copy_interception=True,
        )
        self.app._hid_tap_restart_timer_factory = self._restart_timer_factory(
            []
        )

        self.app._on_raw_button_event("ok", True, "keyboard")
        # A stale READY from the leaking tap must not reclaim ownership.
        self.app._on_hid_tap_status(
            frida_compat.HidTapState.READY.value,
            "hid_interception_verified",
        )

        self.assertFalse(self.app._direct_hid_interception_armed)
        self.assertFalse(self.app._direct_hid_interception_ready)
        self.assertTrue(
            self.app._direct_hid_interception_reverted_pending_restart
        )

    def test_never_verified_arming_does_not_revert_on_raw_event(self):
        # The neutral-wait handover deliberately lets the in-flight key
        # episode reach Windows, so its raw events are expected handover
        # traffic: they must neither revert ownership nor unblock mapping.
        self.app._direct_hid_interception_armed = True
        self.app._direct_hid_interception_ready = False
        self.app._direct_hid_interception_armed_monotonic = (
            time.monotonic() - 30.0
        )
        timers = []
        self.app._hid_tap_restart_timer_factory = self._restart_timer_factory(
            timers
        )

        with mock.patch.object(self.app._button_gestures, "press") as press:
            self.app._on_raw_button_event("ok", True, "keyboard")

        press.assert_not_called()
        self.assertTrue(self.app._direct_hid_interception_armed)
        self.assertFalse(self.app._direct_hid_interception_ready)
        self.assertFalse(
            self.app._direct_hid_interception_reverted_pending_restart
        )
        self.assertEqual(timers, [])

    def test_revert_debounces_to_one_pending_restart_timer(self):
        self._arm_stale_tap_ownership()
        timers = []
        self.app._hid_tap_restart_timer_factory = self._restart_timer_factory(
            timers
        )

        self.app._on_raw_button_event("ok", True, "keyboard")
        with self.app._input_arbitration_lock:
            self.app._schedule_hid_tap_revert_restart_locked()

        self.assertEqual(len(timers), 1)
        self.assertIs(self.app._hid_tap_restart_timer, timers[0][1])
        self.assertEqual(
            timers[0][0],
            app_module._HID_TAP_REVERT_RESTART_DELAY_SECONDS,
        )

    def test_auto_restart_stops_old_tap_and_starts_a_fresh_one(self):
        self._arm_stale_tap_ownership()
        old_tap = mock.Mock(status=frida_compat.HidTapState.READY.value)
        self.app._hid_report_tap = old_tap
        self.app._hid_tap_restart_timer_factory = self._restart_timer_factory(
            []
        )
        instances = []

        class FreshTap:
            def __init__(
                self, _report_handler, *, status_handler, diagnostic_trace,
                selected_key,
            ):
                self.status_handler = status_handler
                self.status = "starting"
                instances.append(self)

            def start(self):
                return True

            def stop(self):
                pass

        self.app._on_raw_button_event("ok", True, "keyboard")
        self.assertTrue(
            self.app._direct_hid_interception_reverted_pending_restart
        )

        with mock.patch.object(
            app_module.frida_compat, "RC003HidReportTap", FreshTap
        ):
            self.app._run_hid_tap_auto_restart()

        old_tap.stop.assert_called_once()
        self.assertIs(self.app._hid_report_tap, instances[0])
        self.assertFalse(
            self.app._direct_hid_interception_reverted_pending_restart
        )
        with mock.patch.object(self.app, "_on_hid_tap_status") as status:
            ready = frida_compat.HidTapState.READY.value
            instances[0].status_handler(ready, "current tap")
            status.assert_called_once_with(ready, "current tap")
            status.reset_mock()
            with mock.patch.object(app_module.frida_compat, "RC003HidReportTap", FreshTap):
                self.app._start_hid_report_tap()
            instances[0].status_handler(ready, "retired tap")
            status.assert_not_called()
            instances[1].status_handler(ready, "replacement tap")
            status.assert_called_once_with(ready, "replacement tap")

    def test_auto_restart_does_not_start_after_stop_requested(self):
        self._arm_stale_tap_ownership()
        old_tap = mock.Mock(status=frida_compat.HidTapState.READY.value)
        self.app._hid_report_tap = old_tap
        with self.app._raw_input_lifecycle_lock:
            self.app._raw_input_stopping = True

        with mock.patch.object(
            app_module.frida_compat, "RC003HidReportTap"
        ) as tap_class, mock.patch.object(
            self.app, "_start_hid_report_tap"
        ) as start_tap:
            self.app._run_hid_tap_auto_restart()

        tap_class.assert_not_called()
        start_tap.assert_not_called()
        old_tap.stop.assert_not_called()
        self.assertIs(self.app._hid_report_tap, old_tap)

    def test_restart_cooldown_extends_the_next_delay(self):
        self.app._hid_tap_auto_restart_last_monotonic = (
            time.monotonic() - 5.0
        )
        timers = []
        self.app._hid_tap_restart_timer_factory = self._restart_timer_factory(
            timers
        )

        with self.app._input_arbitration_lock:
            self.app._schedule_hid_tap_revert_restart_locked()

        cooldown = (
            app_module._HID_TAP_REVERT_RESTART_COOLDOWN_SECONDS
        )
        self.assertGreaterEqual(timers[0][0], cooldown - 5.0 - 0.5)
        self.assertLessEqual(timers[0][0], cooldown)

    def test_restart_attempts_capped_per_window(self):
        self.app._hid_tap_auto_restart_attempts = (
            app_module._HID_TAP_REVERT_RESTART_MAX_ATTEMPTS
        )
        self.app._hid_tap_auto_restart_window_start = time.monotonic()
        timers = []
        self.app._hid_tap_restart_timer_factory = self._restart_timer_factory(
            timers
        )

        with self.assertLogs(self.app._logger, level="WARNING") as captured:
            with self.app._input_arbitration_lock:
                self.app._schedule_hid_tap_revert_restart_locked()
                self.app._schedule_hid_tap_revert_restart_locked()

        self.assertEqual(timers, [])
        exhausted = [
            line for line in captured.output if "exhausted" in line
        ]
        self.assertEqual(len(exhausted), 1)


class PluginModeAndMicCompatibilityTests(_AppWiringTestCase):
    def test_renamed_quick_note_uses_stable_id_and_keeps_capsule(self):
        _stamp_voice_key(self.app._config, 1, name="My renamed note")
        entries = config.voice_key_configs(self.app._config)
        next(entry for entry in entries if entry["id"] == 1).update(
            plugin="vokie", plugin_mode="vokie-quick-note")
        self.app._config["voice_key_configs"] = entries
        bridge = mock.Mock()
        with mock.patch.object(app_module.vokie_bridge, "active_bridge", return_value=bridge), \
             mock.patch.object(self.app, "_show_voice_level_capsule") as show, \
             mock.patch.object(self.app, "_hide_voice_mode_toast") as hide:
            self.assertTrue(self.app._begin_plugin_voice_audio_locked(1))
            bridge.send_audio_start.assert_called_once_with("My renamed note", "vokie-quick-note")
            show.assert_called_once_with()
            self.app._on_plugin_voice_session_accepted()
            hide.assert_not_called()

    def test_plugin_disconnect_clears_quick_note_capsule(self):
        self.app._plugin_voice_mode_is_quick_note = True
        with mock.patch.object(self.app, "_hide_voice_level_capsule") as capsule, \
             mock.patch.object(self.app, "_hide_voice_mode_toast") as toast:
            self.app._on_plugin_voice_link_lost()
        self.assertFalse(self.app._plugin_voice_mode_is_quick_note)
        capsule.assert_called_once_with()
        toast.assert_called_once_with()

    def test_secondary_voice_hold_is_not_chromecast_mic_passthrough(self):
        self.app._bindings["bindings"]["mic"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.DISABLED).to_dict()
        self.app._bindings.setdefault("secondary_bindings", {})["mic"] = {
            "long_press": key_mapping.ButtonAction(key_mapping.ActionKind.VOICE_HOLD).to_dict()
        }
        self.assertFalse(self.app._chromecast_mic_passthrough())
        self.app._publish_voice_mic_blocked_from_mapping()
        self.assertEqual(self.app._runtime_voice_mic_blocked, "")
