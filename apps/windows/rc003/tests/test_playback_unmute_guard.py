import ctypes
import importlib.util
import sys
import threading
import unittest
import unittest.mock
from dataclasses import replace
from pathlib import Path

from motedeck import playback_unmute_guard as guard
from motedeck import voice_playback_session_windows as audio


def session(**overrides):
    base = guard.ObservedSession(
        key="endpoint|instance",
        pid=20,
        image="QQMusic.exe",
        state=audio.AUDIO_SESSION_STATE_ACTIVE,
        muted=False,
        volume=1.0,
    )
    return replace(base, **overrides)


class FakeCatalog:
    def __init__(self, sessions, *, fail_write=False):
        self.sessions = {item.key: item for item in sessions}
        self.events = []
        self.fail_write = fail_write
        self.writes = 0

    def open(self):
        self.events.append("open")

    def snapshot(self):
        self.events.append("snapshot")
        return tuple(self.sessions.values())

    def register(self, key, events):
        self.events.append(("register", key, events))

    def read(self, key):
        return self.sessions.get(key)

    def unmute(self, key):
        self.writes += 1
        self.events.append(("unmute", key))
        if self.fail_write:
            raise OSError("write failed")
        current = self.sessions[key]
        self.sessions[key] = replace(current, muted=False)
        return True

    def close(self):
        self.events.append("close")


class FakeSink:
    def __init__(self, count):
        self.count = count
        self.generation = [0] * count
        self.pending = [False] * count
        self.dead = [False] * count
        self.destroyed = 0

    def slot_pointer(self, index):
        return index + 1

    def set_generation(self, index, generation):
        self.generation[index] = generation

    def clear_generation(self, index):
        self.generation[index] = 0

    def note_mute(self, index, muted, context):
        if not muted or self.generation[index] == 0:
            return False
        if guard.context_is_own(
            None if context is None else context.encode("ascii"),
            b"own",
        ):
            return False
        self.pending[index] = True
        return True

    def take_pending(self, index):
        value = self.pending[index]
        self.pending[index] = False
        return value

    def take_dead(self, index):
        value = self.dead[index]
        self.dead[index] = False
        return value

    def destroy(self):
        self.destroyed += 1
        return 0


class SemanticTests(unittest.TestCase):
    def test_system_sounds_distinguishes_s_ok_from_s_false(self):
        audio._check(audio.S_FALSE)
        audio._check(audio.AUDCLNT_S_NO_SINGLE_PROCESS)
        self.assertIs(audio.interpret_system_sounds(audio.S_OK), True)
        self.assertIs(audio.interpret_system_sounds(audio.S_FALSE), False)
        self.assertIsNone(audio.interpret_system_sounds(-2147024890))
        self.assertIsNone(audio.interpret_system_sounds(2))

    def test_cross_process_success_is_not_a_writable_pid(self):
        self.assertEqual(audio.interpret_process_id(audio.S_OK, 42), 42)
        self.assertIsNone(audio.interpret_process_id(audio.AUDCLNT_S_NO_SINGLE_PROCESS, 42))
        self.assertIsNone(audio.interpret_process_id(audio.S_OK, 0))
        self.assertIsNone(audio.interpret_process_id(-1, 42))

    def test_null_context_is_not_our_guid_and_is_compared_by_value(self):
        own = b"\x11" * 16
        self.assertFalse(guard.context_is_own(None, own))
        copied = bytearray(own)
        self.assertTrue(guard.context_is_own(copied, own))
        copied[0] = 0
        self.assertFalse(guard.context_is_own(copied, own))

    def test_new_mute_true_while_already_muted_is_not_an_edge(self):
        self.assertEqual(guard.mute_transition(False, True), "edge")
        self.assertEqual(guard.mute_transition(True, True), "mute_state_unchanged")
        self.assertEqual(guard.mute_transition(False, False), "readback_not_muted")

    def test_baseline_rejects_pre_mute_volume_zero_inactive_and_capture(self):
        self.assertIsNone(guard.baseline_block(session()))
        self.assertEqual(guard.baseline_block(session(muted=True)), "muted_before_baseline")
        self.assertEqual(guard.baseline_block(session(volume=0.0)), "volume_zero")
        self.assertEqual(guard.baseline_block(session(state=0)), "inactive")
        self.assertEqual(guard.baseline_block(session(flow="Capture")), "capture_flow")
        self.assertEqual(guard.baseline_block(session(system_sounds=True)), "system_sounds")
        self.assertIsNone(guard.baseline_block(session(image="Brave.exe")))
        self.assertEqual(guard.baseline_block(session(image="unknown-player.exe")), "not_allowlisted")
        self.assertIsNone(guard.baseline_block(session(image="WXWork.exe")))


class GuardOrderTests(unittest.TestCase):
    def make(self, sessions, **kwargs):
        catalog = FakeCatalog(sessions, fail_write=kwargs.pop("fail_write", False))
        sinks = []

        def sink_factory(count):
            sink = FakeSink(count)
            sinks.append(sink)
            return sink

        enabled = kwargs.pop("enabled", True)
        subject = guard.PlaybackUnmuteGuard(
            switch_enabled=lambda: enabled() if callable(enabled) else enabled,
            catalog_factory=lambda: catalog,
            sink_factory=sink_factory,
            backend_available=True,
            synchronous=True,
        )
        return subject, catalog, sinks

    def test_switch_off_creates_no_thread_and_does_not_write(self):
        subject, catalog, sinks = self.make([session()], enabled=False)
        subject.start(1)
        self.assertFalse(subject.thread_alive())
        self.assertEqual(sinks, [])
        self.assertEqual(catalog.events, [])
        delivered, opened = guard.deliver_hotkey_then_arm(subject, 0, lambda: True)
        self.assertTrue(delivered)
        self.assertFalse(opened)
        self.assertEqual(catalog.writes, 0)

    def test_write_gate_opens_only_after_hotkey_returns(self):
        subject, catalog, _sinks = self.make([session()])
        subject.start(1)
        self.assertTrue(subject.subscribed(1))
        seen = []

        def deliver():
            seen.append(subject._gate_open)
            seen.append(tuple(subject.writes))
            catalog.sessions["endpoint|instance"] = session(muted=True)
            return True

        delivered, opened = guard.deliver_hotkey_then_arm(subject, 1, deliver)
        self.assertEqual(seen, [False, ()])
        self.assertTrue(delivered and opened)
        self.assertEqual(catalog.writes, 1)
        self.assertEqual(subject.writes, ["endpoint|instance"])

    def test_unready_subscription_still_delivers_and_does_not_write(self):
        subject, catalog, _sinks = self.make([session()])
        delivered, opened = guard.deliver_hotkey_then_arm(subject, 4, lambda: True)
        self.assertTrue(delivered)
        self.assertFalse(opened)
        self.assertEqual(catalog.writes, 0)
        self.assertIn("cancelled", subject.decisions)

    def test_failed_write_is_not_retried(self):
        subject, catalog, sinks = self.make([session()], fail_write=True)
        subject.start(1)
        catalog.sessions["endpoint|instance"] = session(muted=True)
        guard.deliver_hotkey_then_arm(subject, 1, lambda: True)
        self.assertEqual(catalog.writes, 1)
        self.assertIn("write_failed", subject.decisions)
        sinks[0].note_mute(0, True, None)
        subject.inject_mute(0)
        self.assertEqual(catalog.writes, 1)
        self.assertIn("already_restored", subject.decisions)

    def test_volume_change_while_muted_does_not_restore(self):
        subject, catalog, _sinks = self.make([session()])
        subject.start(1)
        guard.deliver_hotkey_then_arm(subject, 1, lambda: True)
        subject._last_muted["endpoint|instance"] = True
        subject._restored.clear()
        catalog.sessions["endpoint|instance"] = session(muted=True)
        subject.inject_mute(0)
        self.assertEqual(catalog.writes, 0)
        self.assertIn("mute_state_unchanged", subject.decisions)

    def test_meeting_candidate_is_eligible_and_marked_unverified(self):
        subject, catalog, _sinks = self.make([session(image="WeCom.exe")])
        subject.start(1)
        self.assertIn("meeting_candidate_unverified", subject.decisions)
        catalog.sessions["endpoint|instance"] = session(image="WeCom.exe", muted=True)
        guard.deliver_hotkey_then_arm(subject, 1, lambda: True)
        self.assertEqual(catalog.writes, 1)

    def test_meeting_audio_mute_after_hotkey_restores_only_previously_audible_session(self):
        meeting = session(key="speakers|meeting", image="WWMApp.exe")
        pre_muted = session(key="speakers|muted", image="WWMApp.exe", muted=True)
        subject, catalog, _sinks = self.make([meeting, pre_muted])
        subject.start(1)
        guard.deliver_hotkey_then_arm(subject, 1, lambda: True)
        self.assertEqual(catalog.writes, 0)

        catalog.sessions[meeting.key] = replace(meeting, muted=True)
        subject.inject_mute(0)

        self.assertEqual(subject.writes, [meeting.key])
        self.assertTrue(catalog.sessions[pre_muted.key].muted)

    def test_recheck_restores_a_second_mute_once_at_the_deadline(self):
        meeting = session(key="speakers|meeting", image="WWMApp.exe")
        muted = replace(meeting, muted=True)
        subject, catalog, _sinks = self.make([meeting])
        subject.start(1)
        guard.deliver_hotkey_then_arm(subject, 1, lambda: True)

        with unittest.mock.patch.object(guard, "monotonic", return_value=10.0) as clock:
            catalog.sessions[meeting.key] = muted
            subject.inject_mute(0)
            self.assertEqual(catalog.writes, 1)

            catalog.sessions[meeting.key] = muted
            clock.return_value = 10.1
            subject.inject_mute(0)
            self.assertEqual(catalog.writes, 1)
            clock.return_value = 10.2
            subject._drain_mutes()
            self.assertEqual(subject.writes, [meeting.key, meeting.key])
            self.assertIn("recheck_restored", subject.decisions)

            catalog.sessions[meeting.key] = muted
            clock.return_value = 10.4
            subject.inject_mute(0)
            self.assertEqual(catalog.writes, 2)

    def test_recheck_respects_release_switch_and_audible_state(self):
        meeting = session(key="speakers|meeting", image="WWMApp.exe")
        for disposition in ("released", "switch_off", "unmuted", "changed_identity"):
            with self.subTest(disposition=disposition):
                subject, catalog, _sinks = self.make([meeting])
                subject.start(1)
                guard.deliver_hotkey_then_arm(subject, 1, lambda: True)

                with unittest.mock.patch.object(guard, "monotonic", return_value=10.0) as clock:
                    catalog.sessions[meeting.key] = replace(meeting, muted=True)
                    subject.inject_mute(0)
                    self.assertEqual(catalog.writes, 1)
                    if disposition != "unmuted":
                        catalog.sessions[meeting.key] = replace(
                            meeting, muted=True,
                            pid=99 if disposition == "changed_identity" else meeting.pid,
                        )
                    if disposition == "released":
                        subject.stop(1)
                    if disposition == "switch_off":
                        subject._switch_at_write_fn = lambda: False

                    clock.return_value = 10.2
                    subject._drain_mutes()
                    self.assertEqual(catalog.writes, 1)
                    self.assertEqual(subject._rechecks, {})

    def test_cancel_closes_without_a_write_and_without_a_thread(self):
        subject, catalog, sinks = self.make([session()])
        subject.start(1)
        subject.cancel(1)
        self.assertFalse(subject.thread_alive())
        self.assertIn("close", catalog.events)
        self.assertEqual(sinks[0].destroyed, 1)
        self.assertEqual(catalog.writes, 0)


class ClassifyWindowTests(unittest.TestCase):
    def test_classify_settle_and_tail_constants_stay_put(self):
        source = (Path(__file__).resolve().parents[1] / "src" / "motedeck" / "app_constants.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("_VOICE_TAP_MAX_SECONDS = 0.18", source)
        self.assertIn("_IME_VOICE_ARM_SETTLE_SECONDS = 0.05", source)
        # constant so a later configurable IME T cannot silently retune ASR.
        self.assertIn("_IME_VOICE_RELEASE_TAIL_SECONDS = 0.3", source)
        voice_config_source = (
            Path(__file__).resolve().parents[1] / "src" / "motedeck" / "app_voice_config.py"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "return self._voice_current_tap_policy().threshold_seconds",
            voice_config_source,
        )


class RegistrationLifetimeTests(unittest.TestCase):
    def test_failed_register_is_not_unregistered_and_release_follows_success(self):
        subscription = audio.RenderSubscription()
        control = ctypes.c_void_p(1)
        events = ctypes.c_void_p(2)
        calls = []

        def hr(pointer, index, types=(), *args):
            calls.append(("hr", index))
            return -1

        with unittest.mock.patch.object(audio, "_hr", side_effect=hr):
            subscription._controls["key"] = control
            with self.assertRaises(OSError):
                subscription.register("key", events)
        self.assertNotIn("key", subscription._registered)

        def hr_ok(pointer, index, types=(), *args):
            calls.append(("hr", index))
            return 0

        def release(pointer):
            calls.append(("release", int(pointer.value or 0)))

        manager = ctypes.c_void_p(3)
        subscription._registered["key"] = (control, events)
        subscription._owned = [manager, control]
        subscription._ole = None
        with unittest.mock.patch.object(audio, "_hr", side_effect=hr_ok), \
                unittest.mock.patch.object(audio, "_release", side_effect=release):
            subscription.close()
        self.assertEqual(
            calls,
            [("hr", audio.INDEX_REGISTER_NOTIFICATION),
             ("hr", audio.INDEX_UNREGISTER_NOTIFICATION),
             ("release", 1),
             ("release", 3)],
        )
        self.assertTrue(subscription.close())

    def test_negative_unregister_keeps_references_and_destroy_is_not_retried(self):
        subscription = audio.RenderSubscription()
        control = ctypes.c_void_p(11)
        manager = ctypes.c_void_p(13)
        events = ctypes.c_void_p(12)
        releases = []

        def hr(pointer, index, types=(), *args):
            self.assertEqual(index, audio.INDEX_UNREGISTER_NOTIFICATION)
            return -2147024891

        def release(pointer):
            releases.append(int(pointer.value or 0))

        subscription._registered["key"] = (control, events)
        subscription._owned = [manager, control]
        subscription._controls["key"] = control
        subscription._ole = None
        with unittest.mock.patch.object(audio, "_hr", side_effect=hr), \
                unittest.mock.patch.object(audio, "_release", side_effect=release):
            self.assertFalse(subscription.close())
            self.assertFalse(subscription.close())
        self.assertEqual(releases, [])
        self.assertIn("key", subscription._registered)
        self.assertEqual(subscription._owned, [manager, control])

        class HeldSink:
            def __init__(self):
                self.count = 1
                self.destroys = 0
                self.cleared = 0

            def clear_generation(self, index):
                self.cleared += 1

            def destroy(self):
                self.destroys += 1
                return 1

        class HeldCatalog:
            def __init__(self, inner):
                self.inner = inner

            def close(self):
                return self.inner.close()

        sink = HeldSink()
        subject = guard.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            backend_available=True,
            synchronous=True,
        )
        subject._release_subscription(sink, HeldCatalog(subscription))
        self.assertEqual(sink.destroys, 1)
        self.assertEqual(sink.cleared, 1)
        self.assertEqual(releases, [])
        self.assertIn("unregister_failed", subject.decisions)
        self.assertIn("callback_leak", subject.decisions)


class DiskSwitchTests(unittest.TestCase):
    def test_write_time_read_fails_closed_without_touching_memory_flag(self):
        from tempfile import TemporaryDirectory
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        path = Path(root.name) / "config.json"
        self.assertFalse(guard.read_playback_unmute_switch(path))
        path.write_text("{", encoding="utf-8")
        self.assertFalse(guard.read_playback_unmute_switch(path))
        path.write_text("[]", encoding="utf-8")
        self.assertFalse(guard.read_playback_unmute_switch(path))
        path.write_text('{"playback_unmute_on_voice": 2}', encoding="utf-8")
        self.assertFalse(guard.read_playback_unmute_switch(path))
        path.write_text('{"playback_unmute_on_voice": -1}', encoding="utf-8")
        self.assertFalse(guard.read_playback_unmute_switch(path))
        path.write_text('{"playback_unmute_on_voice": 1}', encoding="utf-8")
        self.assertTrue(guard.read_playback_unmute_switch(path))
        path.unlink()
        self.assertFalse(guard.read_playback_unmute_switch(None))
        self.assertFalse(guard.read_playback_unmute_switch(path))

    def test_disk_off_blocks_write_while_memory_flag_stays_on(self):
        from tempfile import TemporaryDirectory
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        path = Path(root.name) / "config.json"
        path.write_text('{"playback_unmute_on_voice": false}', encoding="utf-8")
        catalog = FakeCatalog([session(key="endpoint|qq")])
        sinks = []

        def sink_factory(count):
            sink = FakeSink(count)
            sinks.append(sink)
            return sink

        subject = guard.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            switch_at_write=lambda: guard.read_playback_unmute_switch(path),
            catalog_factory=lambda: catalog,
            sink_factory=sink_factory,
            backend_available=True,
            synchronous=True,
        )
        subject.start(1)
        catalog.sessions["endpoint|qq"] = session(key="endpoint|qq", muted=True)
        delivered, opened = guard.deliver_hotkey_then_arm(subject, 1, lambda: True)
        self.assertTrue(delivered and opened)
        self.assertEqual(catalog.writes, 0)
        self.assertIn("switch_off_at_write", subject.decisions)

    def test_hotkey_enabled_helper_does_not_read_the_file(self):
        source = (
            Path(__file__).resolve().parents[1] / "src" / "motedeck" / "app_voice_capture.py"
        ).read_text(encoding="utf-8")
        start = source.index("def _playback_unmute_enabled")
        end = source.index("def _playback_unmute_switch_on_disk", start)
        memory = source[start:end]
        self.assertNotIn("read_playback_unmute_switch", memory)
        self.assertNotIn("_config_path", memory)
        disk = source[end:source.index("def _ensure_playback_unmute_guard", end)]
        self.assertIn("read_playback_unmute_switch(self._config_path)", disk)

    def test_volume_zero_observation_is_not_a_later_edge(self):
        catalog = FakeCatalog([session(key="endpoint|qq")])
        sinks = []

        def sink_factory(count):
            sinks.append(FakeSink(count))
            return sinks[-1]

        subject = guard.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            catalog_factory=lambda: catalog,
            sink_factory=sink_factory,
            backend_available=True,
            synchronous=True,
        )
        subject.start(4)
        guard.deliver_hotkey_then_arm(subject, 4, lambda: True)
        catalog.sessions["endpoint|qq"] = session(key="endpoint|qq", muted=True, volume=0.0)
        self.assertTrue(subject.inject_mute(0, None))
        self.assertIn("volume_zero", subject.decisions)
        catalog.sessions["endpoint|qq"] = session(key="endpoint|qq", muted=True, volume=1.0)
        self.assertTrue(subject.inject_mute(0, None))
        self.assertEqual(catalog.writes, 0)
        self.assertIn("mute_state_unchanged", subject.decisions)

    def test_image_lookup_failure_does_not_reuse_cached_name(self):
        catalog = guard.WindowsRenderCatalog.__new__(guard.WindowsRenderCatalog)
        catalog._images = {"endpoint|qq": "QQMusic.exe"}
        catalog._audio = audio
        reading = audio.RenderReading(
            key="endpoint|qq",
            endpoint_id="endpoint",
            instance_id="qq",
            pid=50,
            state=1,
            muted=True,
            volume=1.0,
            system_sounds=False,
        )
        original = audio.process_image_name
        audio.process_image_name = lambda pid: ""
        try:
            observed = catalog._observe(reading)
        finally:
            audio.process_image_name = original
        self.assertEqual(observed.image, "")

    def test_key_up_failures_stop_the_open_generation(self):
        source = (
            Path(__file__).resolve().parents[1] / "src" / "motedeck" / "app_voice_capture.py"
        ).read_text(encoding="utf-8")
        import ast
        tree = ast.parse(source)
        method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                      and node.name == "_apply_ime_voice_key_up_locked")
        newer = next(node for node in method.body if isinstance(node, ast.If)
                     and isinstance(node.test, ast.Call)
                     and getattr(node.test.func, "attr", None) == "_ime_voice_newer_press_owns_controller_locked")
        # Check each actual release-failure branch, not the text between the
        # first two returns (restoration now has its own early failure return).
        for branch in (newer.body, method.body):
            stop, reconnect, result = branch[-3:]
            self.assertEqual(ast.unparse(stop), "self._stop_committed_playback_unmute_locked()")
            self.assertEqual(ast.unparse(reconnect), "self._supervisor.request_reconnect()")
            self.assertEqual(ast.unparse(result), "return False")



class DisclosureSourceTests(unittest.TestCase):
    def test_voice_page_puts_meeting_and_manual_mute_risks_first(self):
        page = (
            Path(__file__).resolve().parents[1]
            / "src" / "motedeck" / "qml" / "VoicePage.qml"
        ).read_text(encoding="utf-8")
        self.assertIn("会议声音可能外放", page)
        self.assertIn("手动静音也可能被恢复", page)
        self.assertIn("首次恢复后复查一次", page)
        self.assertIn("Accessible.description:", page)
        self.assertIn("不能保证零延迟", page)
        self.assertIn("SettingsController.playbackUnmuteHealthText", page)
        self.assertIn("开关只保存偏好", page)
        self.assertNotIn("默认关闭。会议声音可能从扬声器外放", page)
        self.assertLess(
            page.index("会议声音可能外放"),
            page.index("适用于白名单中的应用"),
        )


class SinkLocationTests(unittest.TestCase):
    def test_source_checkout_searches_cython_stage_not_src_build(self):
        package = Path("/work/apps/windows/rc003/src/motedeck")
        found = guard.sink_library_candidates(package)
        self.assertIn(package, found)
        self.assertIn(
            Path("/work/apps/windows/rc003/build/cython-stage/src/motedeck"),
            found,
        )
        self.assertIn(Path("/work/apps/windows/rc003/build"), found)
        self.assertNotIn(Path("/work/apps/windows/rc003/src/build"), found)

    def test_real_package_layout_matches_this_checkout(self):
        package = Path(guard.__file__).resolve().parent
        found = guard.sink_library_candidates(package)
        self.assertEqual(package.name, "motedeck")
        self.assertIn(package.parents[1] / "build" / "cython-stage" / "src" / "motedeck", found)


class AsyncCallbackTests(unittest.TestCase):
    def make(self):
        import threading
        catalog = FakeCatalog([session(key="endpoint|qq")])
        catalog.wrote = threading.Event()
        original_unmute = catalog.unmute

        def unmute(key):
            result = original_unmute(key)
            catalog.wrote.set()
            return result

        catalog.unmute = unmute
        sinks = []

        def sink_factory(count):
            sink = FakeSink(count)
            sinks.append(sink)
            return sink

        subject = guard.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            catalog_factory=lambda: catalog,
            sink_factory=sink_factory,
            backend_available=True,
            synchronous=False,
        )

        class IdleWake:
            def __init__(self):
                self._event = threading.Event()
                self.entries = 0
                self.idle_with_gate = threading.Event()
                self.handle = None

            def wake(self):
                self._event.set()

            def wait(self, timeout=None):
                self.entries += 1
                if subject._gate_open:
                    self.idle_with_gate.set()
                self._event.wait(timeout)
                self._event.clear()

            def close(self):
                self.wake()

        subject._wake = IdleWake()
        subject.ready = threading.Event()
        original_decide = subject._decide

        def decide(reason):
            original_decide(reason)
            if reason == "subscribed":
                subject.ready.set()

        subject._decide = decide
        return subject, catalog, sinks

    def test_callback_after_worker_is_idle_restores_without_sleep(self):
        subject, catalog, sinks = self.make()
        subject.start(7)
        self.assertTrue(subject.ready.wait(2))
        self.assertTrue(subject.subscribed(7))
        delivered, opened = guard.deliver_hotkey_then_arm(subject, 7, lambda: True)
        self.assertTrue(delivered and opened)
        self.assertTrue(subject._wake.idle_with_gate.wait(2))
        self.assertEqual(catalog.writes, 0)
        catalog.sessions["endpoint|qq"] = session(key="endpoint|qq", muted=True)
        entries = subject._wake.entries
        self.assertTrue(subject.inject_mute(0, None))
        self.assertTrue(catalog.wrote.wait(2), subject.decisions)
        self.assertEqual(catalog.writes, 1)
        self.assertGreaterEqual(subject._wake.entries, entries)
        self.assertFalse(sinks[0].pending[0])
        subject.stop(7)
        subject.shutdown()

    def test_teardown_unregisters_before_one_destroy(self):
        subject, catalog, sinks = self.make()
        subject.start(3)
        self.assertTrue(subject.ready.wait(2))
        self.assertTrue(subject.subscribed(3))
        order = []
        finished = __import__("threading").Event()
        original_close = catalog.close
        original_clear = sinks[0].clear_generation

        def close():
            order.append("close")
            original_close()

        def clear(index):
            order.append("clear")
            original_clear(index)

        def destroy():
            order.append("destroy")
            finished.set()
            return 1

        catalog.close = close
        sinks[0].clear_generation = clear
        sinks[0].destroy = destroy
        subject.stop(3)
        self.assertTrue(finished.wait(2))
        self.assertEqual(order, ["clear", "close", "destroy"])
        self.assertEqual(order.count("destroy"), 1)
        self.assertIn("callback_leak", subject.decisions)
        subject.shutdown()


@unittest.skipUnless(sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8,
                     "requires the Windows x64 playback component")
class NativeSinkTests(unittest.TestCase):
    def test_real_sink_accepts_a_mute_after_arming(self):
        wake = guard._Win32Wake()
        self.addCleanup(wake.close)
        sink = guard.NativeSink(1, wake.handle)
        self.addCleanup(sink.destroy)
        self.assertTrue(sink.slot_pointer(0))
        self.assertFalse(sink.note_mute(0, True, None))

        sink.set_generation(0, 1)
        self.assertTrue(sink.note_mute(0, True, None))
        self.assertTrue(sink.take_pending(0))
        self.assertFalse(sink.take_pending(0))

    def test_native_wait_runs_recheck_without_another_mute_notification(self):
        meeting = session(key="speakers|meeting", image="WWMApp.exe")
        muted = replace(meeting, muted=True)
        catalog = FakeCatalog([meeting])
        subject = guard.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            catalog_factory=lambda: catalog,
        )
        self.addCleanup(subject._wake.close)
        self.addCleanup(subject.shutdown)
        subscribed = threading.Event()
        rechecked = threading.Event()
        decide = subject._decide

        def observe(reason):
            decide(reason)
            if reason == "subscribed":
                subscribed.set()
            elif reason == "restored":
                catalog.sessions[meeting.key] = muted
            elif reason == "recheck_restored":
                rechecked.set()

        subject._decide = observe
        subject.start(1)
        self.assertTrue(subscribed.wait(2), subject.decisions)

        def deliver():
            catalog.sessions[meeting.key] = muted
            return True

        self.assertEqual(guard.deliver_hotkey_then_arm(subject, 1, deliver), (True, True))
        self.assertTrue(rechecked.wait(2), subject.decisions)
        self.assertEqual(subject.writes, [meeting.key, meeting.key])


class ProbeSkipTests(unittest.TestCase):
    def test_probe_on_non_windows_is_not_a_pass(self):
        path = Path(__file__).resolve().parents[1] / "probe" / "playback_unmute_event_probe.py"
        spec = importlib.util.spec_from_file_location("playback_unmute_event_probe", path)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        if probe.sys.platform == "win32":
            self.skipTest("manual Windows probe is not part of this Linux run")
        self.assertEqual(probe.main([]), 2)


if __name__ == "__main__":
    unittest.main()
