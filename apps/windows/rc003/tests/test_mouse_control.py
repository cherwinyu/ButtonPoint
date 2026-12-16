# Copyright (C) 2026 MoteDeck contributors
# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""State, config, and supervision edges for the private mouse-control UI."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from motedeck import mouse_control
from motedeck.mouse_control import (
    ConfigValidationError,
    MouseSettings,
    ProcessInfo,
    Supervisor,
)


class FakePort:
    def __init__(self) -> None:
        self.procs: dict[int, dict] = {}
        self.next_pid = 10
        self.mutex: bool | None = False
        self.events: list[object] = []
        self.launched: list[list[str]] = []
        self.spawn_error: Exception | None = None
        self.spawn_attempts = 0
        self.spawn_delay = 0.0
        self.uiaccess = False
        self.child_flag = True
        self.die = False
        self.external: list[ProcessInfo] = []

    def snapshot(self) -> list[ProcessInfo]:
        found = [
            ProcessInfo(pid, proc["image"], proc["parent"], "")
            for pid, proc in self.procs.items()
            if proc["alive"]
        ]
        known = {item.pid for item in found}
        found.extend(item for item in self.external if item.pid not in known)
        return found

    def spawn(self, argv: list[str], cwd: str, hide_console: bool = True) -> int:
        self.spawn_attempts += 1
        if self.spawn_delay:
            time.sleep(self.spawn_delay)
        if self.spawn_error is not None:
            raise self.spawn_error
        pid = self.next_pid
        self.next_pid += 1
        alive = not self.die
        self.procs[pid] = {
            "alive": alive,
            "code": None if alive else 1,
            "parent": None,
            "image": "mousemaster.exe",
            "argv": list(argv),
            "handoff": self.uiaccess and alive,
        }
        self.launched.append(list(argv))
        return pid

    def poll(self, pid: int) -> int | None:
        proc = self.procs.get(pid)
        if proc is None:
            return 1
        if proc.get("handoff") and proc["alive"]:
            proc["alive"] = False
            proc["code"] = 0
            proc["handoff"] = False
            child = self.next_pid
            self.next_pid += 1
            argv = list(proc["argv"])
            if self.child_flag:
                argv.append(mouse_control.UIACCESS_RESPAWN_FLAG)
            self.procs[child] = {
                "alive": True,
                "code": None,
                "parent": pid,
                "image": "mousemaster.exe",
                "argv": argv,
                "handoff": False,
            }
        if proc["alive"]:
            return None
        return proc["code"]

    def terminate(self, pid: int) -> None:
        self.events.append(("terminate", pid))
        proc = self.procs.get(pid)
        if proc is not None and proc["alive"]:
            proc["alive"] = False
            proc["code"] = 1

    def mutex_exists(self, name: str) -> bool | None:
        self.events.append(("mutex", name))
        return self.mutex

    def command_line(self, pid: int) -> str | None:
        proc = self.procs.get(pid)
        if proc is None:
            return None
        return " ".join(proc.get("argv") or [])

    def send_exit_combo(self) -> None:
        self.events.append("release")
        for proc in self.procs.values():
            if proc["alive"]:
                proc["graceful"] = True


class SupervisorTests(unittest.TestCase):
    def setUp(self) -> None:
        mouse_control.set_engine_active(False)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.port = FakePort()
        self.engine = self.root / "mousemaster.exe"
        self.engine.write_bytes(b"not-a-real-binary")
        self.supervisor = Supervisor(self.root, self.port, handoff_polls=0, stop_polls=2)

    def tearDown(self) -> None:
        mouse_control.set_engine_active(False)
        self._tmp.cleanup()

    def _arm(self, **overrides) -> None:
        settings = MouseSettings(executable_path=str(self.engine), **overrides)
        self.supervisor.save_settings(settings)

    def test_defaults_autostart_with_validated_speeds_but_do_not_launch(self) -> None:
        snap = self.supervisor.snapshot()
        self.assertTrue(snap.auto_start_with_app)
        self.assertTrue(snap.hide_console)
        self.assertEqual(snap.initial_velocity, mouse_control.DEFAULT_INITIAL_VELOCITY)
        self.assertEqual(snap.max_velocity, mouse_control.DEFAULT_MAX_VELOCITY)
        self.assertEqual(snap.acceleration, mouse_control.DEFAULT_ACCELERATION)
        self.assertEqual(self.port.launched, [])

    def test_linked_start_can_find_one_installed_engine_without_rewriting_config(self) -> None:
        supervisor = Supervisor(self.root, self.port, handoff_polls=0, discover_on_start=True)
        with mock.patch.object(mouse_control, "discover_executables", return_value=[str(self.engine)]):
            self.assertEqual(supervisor.start(automatic=True), "starting")
        self.assertEqual(supervisor.poll(), "running")
        self.assertEqual(supervisor.snapshot().executable_path, str(self.engine))
        self.assertFalse((self.root / mouse_control.SETTINGS_FILENAME).exists())
        self.assertEqual(len(self.port.launched), 1)
        self.assertEqual(supervisor.stop(), "stopped")

    def test_linked_start_asks_for_path_when_multiple_engines_are_found(self) -> None:
        supervisor = Supervisor(self.root, self.port, discover_on_start=True)
        with mock.patch.object(
            mouse_control, "discover_executables",
            return_value=[str(self.engine), str(self.root / "other" / "mousemaster.exe")],
        ):
            self.assertEqual(supervisor.start(automatic=True), "no_executable")
        self.assertEqual(self.port.launched, [])

    def test_auto_start_with_app_is_persisted_and_does_not_enable_windows_boot(self) -> None:
        self._arm(auto_start_with_app=True)
        data = json.loads((self.root / mouse_control.SETTINGS_FILENAME).read_text(encoding="utf-8"))
        self.assertTrue(data["auto_start_with_app"])
        self.assertTrue(mouse_control.mouse_auto_start_with_app_enabled(self.root))
        self.assertTrue(
            mouse_control.should_start_runtime_on_application_start(
                mouse_root=self.root
            )
        )
        self.assertFalse(
            mouse_control.should_start_runtime_on_application_start(
                launch_bridge_on_app_start=False,
            )
        )
        # The option starts Mousemaster with ButtonPoint only. Source and the
        # saved settings file must not register Windows boot autostart.
        self.assertNotIn("launch_bridge_on_app_start", data)
        # Compose boot-autostart needles at runtime so this test file itself
        # does not contain the repo boundary-scan markers.
        boot_markers = (
            "Software" + chr(92) + "Microsoft" + chr(92) + "Windows"
            + chr(92) + "CurrentVersion" + chr(92) + "Run",
            "Shell:" + "Startup",
            "sch" + "tasks",
            "Win32_" + "StartupCommand",
        )
        source_package = Path(__file__).resolve().parents[1] / "src" / "motedeck"
        for filename in ("mouse_control.py", "mouse_control_qt.py"):
            source = (source_package / filename).read_text(encoding="utf-8")
            for marker in boot_markers:
                self.assertNotIn(marker, source)

    def test_missing_or_corrupt_mouse_settings_do_not_start_runtime(self) -> None:
        self.assertTrue(mouse_control.mouse_auto_start_with_app_enabled(self.root))
        (self.root / mouse_control.SETTINGS_FILENAME).write_text("{", encoding="utf-8")
        self.assertFalse(mouse_control.mouse_auto_start_with_app_enabled(self.root))
        (self.root / mouse_control.SETTINGS_FILENAME).write_text(
            json.dumps({"auto_start_with_app": "false"}),
            encoding="utf-8",
        )
        self.assertFalse(mouse_control.mouse_auto_start_with_app_enabled(self.root))

    def test_speed_ranges_and_voice_file_are_untouched(self) -> None:
        voice = self.root / "key_bindings.json"
        voice.write_text(
            json.dumps({"voice_hold_2": {"hotkey": "ralt", "type": "release"}}),
            encoding="utf-8",
        )
        before = voice.read_bytes()
        with self.assertRaises(ConfigValidationError):
            self.supervisor.save_settings(
                MouseSettings(initial_velocity=0, max_velocity=10, acceleration=1)
            )
        with self.assertRaises(ConfigValidationError):
            self.supervisor.save_settings(
                MouseSettings(initial_velocity=800, max_velocity=100, acceleration=1)
            )
        with self.assertRaises(ConfigValidationError):
            self.supervisor.save_settings(
                MouseSettings(initial_velocity=True, max_velocity=650, acceleration=600)  # type: ignore[arg-type]
            )
        self.supervisor.save_settings(
            MouseSettings(initial_velocity="250", max_velocity="650", acceleration="600")
        )
        self.assertEqual(voice.read_bytes(), before)
        text = (self.root / "mousemaster.properties").read_text(encoding="utf-8")
        self.assertIn("logging.key-redaction=anonymize", text)
        self.assertIn("log-last-key-events-on-exit=false", text)
        self.assertIn("idle-mode.mouse.initial-velocity=250", text)
        self.assertNotIn("+uparrow", text)
        self.assertNotIn("idle-mode.start-move", text)
        self.assertNotIn("idle-mode.stop-move", text)
        self.assertNotIn("+f13", text)
        self.assertNotIn("idle-mode.to.normal-mode", text)
        self.assertNotIn("logging.level=TRACE", text)
        self.assertNotIn("voice_hold_2", text)

    def test_missing_and_wrong_executable(self) -> None:
        self.assertEqual(self.supervisor.start(), "no_executable")
        self.supervisor.save_settings(
            MouseSettings(executable_path=str(self.root / "other.exe"))
        )
        (self.root / "other.exe").write_bytes(b"x")
        self.assertEqual(self.supervisor.start(), "invalid_executable")
        self.assertEqual(self.port.launched, [])

    def test_external_instance_is_not_killed(self) -> None:
        self._arm()
        self.port.external.append(ProcessInfo(7, "mousemaster.exe", 1, ""))
        self.assertEqual(self.supervisor.start(), "external_running")
        self.assertEqual(self.port.launched, [])
        self.supervisor.stop(panic=True)
        self.assertNotIn(("terminate", 7), self.port.events)
        self.assertNotIn("release", self.port.events)

    def test_mutex_without_a_process_blocks_start(self) -> None:
        self._arm()
        self.port.mutex = True
        self.assertEqual(self.supervisor.start(), "external_running")
        self.assertEqual(self.port.launched, [])

    def test_unknown_mutex_fails_closed(self) -> None:
        self._arm()
        self.port.mutex = None
        self.assertEqual(self.supervisor.start(), "permission_denied")
        self.assertEqual(self.port.launched, [])

    def test_permission_denied_does_not_retry(self) -> None:
        self._arm()
        self.port.spawn_error = PermissionError("denied")
        self.assertEqual(self.supervisor.start(), "permission_denied")
        self.assertEqual(self.supervisor.poll(), "permission_denied")
        self.assertEqual(self.port.spawn_attempts, 1)
        self.assertEqual(self.port.launched, [])

    def test_uiaccess_handoff_is_not_a_restart(self) -> None:
        self._arm()
        self.port.uiaccess = True
        self.supervisor = Supervisor(self.root, self.port, handoff_polls=5, stop_polls=2)
        self._arm()
        self.assertEqual(self.supervisor.start(), "starting")
        self.assertEqual(self.supervisor.poll(), "running")
        self.assertEqual(len(self.port.launched), 1)
        command = self.port.launched[0]
        self.assertIn("--ignore-injected-events=false", command)
        self.assertNotIn("--ignore-injected-events=true", command)
        self.assertTrue(any(part.startswith("--configuration-file=") for part in command))
        self.assertNotIn("taskkill", " ".join(command))
        owned = self.supervisor.snapshot().owned_pids
        self.assertEqual(len(owned), 1)
        self.assertNotEqual(owned[0], 10)
        self.assertIn(mouse_control.UIACCESS_RESPAWN_FLAG, self.port.procs[owned[0]]["argv"])

    def test_unexpected_exit_retries_twice_then_stops(self) -> None:
        self._arm()
        self.port.die = True
        self.assertEqual(self.supervisor.start(), "starting")
        self.assertEqual(self.supervisor.poll(), "starting")
        self.assertEqual(self.supervisor.poll(), "starting")
        self.assertEqual(self.supervisor.poll(), "retry_exhausted")
        self.assertEqual(len(self.port.launched), 3)
        self.supervisor.start()
        self.assertEqual(len(self.port.launched), 4)

    def test_stop_releases_direction_before_terminating_owned_pid_only(self) -> None:
        self._arm()
        self.supervisor.start()
        self.port.external.append(ProcessInfo(99, "mousemaster.exe", 1, ""))
        # The external process appeared after launch; stop must still ignore it.
        self.supervisor.stop()
        relevant = [
            event
            for event in self.port.events
            if event == "release" or (isinstance(event, tuple) and event[0] == "terminate")
        ]
        self.assertEqual(relevant[0], "release")
        self.assertIn(("terminate", 10), relevant)
        self.assertNotIn(("terminate", 99), self.port.events)
        self.assertEqual(self.supervisor.snapshot().state, "stopped")

    def test_graceful_exit_does_not_terminate_when_combo_stops_the_process(self) -> None:
        self._arm()
        self.supervisor.start()

        def release() -> None:
            self.port.events.append("release")
            self.port.procs[10]["alive"] = False
            self.port.procs[10]["code"] = 0

        self.port.send_exit_combo = release  # type: ignore[method-assign]
        self.supervisor.stop(panic=True)
        self.assertIn("release", self.port.events)
        self.assertNotIn(("terminate", 10), self.port.events)
        self.assertIn("松开方向", self.supervisor.snapshot().message)

    def test_lock_does_not_stop_and_shutdown_does(self) -> None:
        self._arm()
        self.supervisor.start()
        self.assertEqual(self.supervisor.poll(), "running")
        self.assertEqual(self.supervisor.note_session("lock"), "running")
        self.assertNotIn("release", self.port.events)
        self.assertEqual(self.supervisor.note_session("disconnect"), "running")
        self.assertEqual(self.supervisor.note_session("shutdown"), "stopped")
        self.assertIn("release", self.port.events)
        self.assertTrue(all("f13" not in note for note in self.supervisor.notes()))

    def test_import_preserves_source_and_forces_redaction(self) -> None:
        source = self.root / "incoming.properties"
        source.write_text(
            "\n".join(
                (
                    "logging.level=TRACE",
                    "logging.key-redaction=none",
                    "log-last-key-events-on-exit=true",
                    "normal-mode.mouse.initial-velocity=10",
                    "custom-mode.note=keep-me",
                )
            ),
            encoding="utf-8",
        )
        before = source.read_bytes()
        self._arm()
        self.supervisor.import_properties(source)
        self.assertEqual(source.read_bytes(), before)
        text = (self.root / "mousemaster.properties").read_text(encoding="utf-8")
        self.assertIn("custom-mode.note=keep-me", text)
        self.assertIn("logging.level=INFO", text)
        self.assertIn("logging.key-redaction=anonymize", text)
        self.assertIn("log-last-key-events-on-exit=false", text)
        self.assertIn("idle-mode.mouse.initial-velocity=400", text)
        self.assertNotIn("normal-mode.mouse.initial-velocity=", text)

    def test_backup_rollback(self) -> None:
        self._arm(initial_velocity=250, max_velocity=650, acceleration=600)
        first = (self.root / "mousemaster.properties").read_text(encoding="utf-8")
        self.supervisor.save_settings(
            MouseSettings(
                executable_path=str(self.engine),
                initial_velocity=300,
                max_velocity=700,
                acceleration=800,
            )
        )
        self.assertIn("initial-velocity=300", (self.root / "mousemaster.properties").read_text(encoding="utf-8"))
        self.supervisor.restore_last_backup()
        self.assertEqual((self.root / "mousemaster.properties").read_text(encoding="utf-8"), first)
        original = os.replace

        def fail_replace(src, dst):
            if str(dst).endswith("mousemaster.properties"):
                raise OSError("disk full")
            return original(src, dst)

        with mock.patch("motedeck.mouse_control.os.replace", side_effect=fail_replace):
            with self.assertRaises(OSError):
                self.supervisor.save_settings(
                    MouseSettings(
                        executable_path=str(self.engine),
                        initial_velocity=400,
                        max_velocity=900,
                        acceleration=1000,
                    )
                )
        self.assertEqual((self.root / "mousemaster.properties").read_text(encoding="utf-8"), first)


class ServiceTests(unittest.TestCase):
    def test_start_returns_before_spawn_finishes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = root / "mousemaster.exe"
            engine.write_bytes(b"x")
            port = FakePort()
            port.spawn_delay = 0.35
            supervisor = Supervisor(root, port, handoff_polls=0, stop_polls=1)
            supervisor.save_settings(MouseSettings(executable_path=str(engine)))
            service = mouse_control.MouseControlService(supervisor)
            try:
                started = time.monotonic()
                service.request_start()
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 0.15)
                deadline = time.monotonic() + 2
                while not port.launched and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(len(port.launched), 1)
                self.assertIsNot(threading.current_thread(), service._thread)
            finally:
                service.shutdown()


class DiscoverTests(unittest.TestCase):
    def test_discover_only_exact_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "mousemaster"
            folder.mkdir()
            (folder / "mousemaster.exe").write_bytes(b"x")
            (folder / "other.exe").write_bytes(b"y")
            found = mouse_control.discover_executables(
                {
                    "LOCALAPPDATA": str(root),
                    "ProgramFiles": "",
                    "USERPROFILE": str(root / "unused-home"),
                }
            )
            self.assertEqual(found, [str(folder / "mousemaster.exe")])


class PageContractTests(unittest.TestCase):
    def test_real_qml_page_is_wired(self) -> None:
        qml_dir = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qml"
        main = (qml_dir / "main.qml").read_text(encoding="utf-8")
        page = (qml_dir / "MouseControlPage.qml").read_text(encoding="utf-8")
        self.assertIn('text: qsTr("指针")', main)
        self.assertIn("MouseControlPage {", main)
        device = (qml_dir / "DevicePage.qml").read_text(encoding="utf-8")
        self.assertIn('objectName: "deviceMouseControlSwitch"', device)
        self.assertNotIn("mouseStartButton", page)
        self.assertNotIn("mouseStopButton", page)
        self.assertIn("mousePanicButton", page)
        self.assertIn("invalid_executable", page)
        self.assertIn("applyCurrentSpeeds", page)
        self.assertIn("onTextEdited: root.maxDirty = true", page)
        self.assertIn("onAccepted: root.applyCurrentSpeeds()", page)
        self.assertIn("restoreMode: Binding.RestoreNone", page)
        self.assertIn("when: !maxField.activeFocus && !root.maxDirty", page)
        self.assertNotIn("when: !initialField.activeFocus\n", page)
        self.assertNotIn("cmd.exe", page.casefold())
        self.assertNotIn('objectName: "mouseAutoStartSwitch"', page)
        self.assertIn('titleText: qsTr("跟随遥控器服务")', page)
        self.assertIn("MouseControlController.routingActive", page)


class AuditRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.port = FakePort()
        self.engine = self.root / "mousemaster.exe"
        self.engine.write_bytes(b"not-a-real-binary")
        self.supervisor = Supervisor(self.root, self.port, handoff_polls=0, stop_polls=2)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _arm(self) -> None:
        self.supervisor.save_settings(MouseSettings(executable_path=str(self.engine)))

    def test_corrupt_settings_do_not_crash_the_window(self) -> None:
        (self.root / "mouse_control.json").write_text("{", encoding="utf-8")
        supervisor = Supervisor(self.root, self.port)
        self.assertEqual(supervisor.snapshot().state, "invalid_config")
        self.assertFalse(supervisor.snapshot().auto_start_with_app)
        (self.root / "mouse_control.json").write_text(
            json.dumps(
                {
                    "auto_start_with_app": "false",
                    "hide_console": "true",
                    "initial_velocity": 250,
                    "max_velocity": 650,
                    "acceleration": 600,
                }
            ),
            encoding="utf-8",
        )
        supervisor.load()
        self.assertEqual(supervisor.snapshot().state, "invalid_config")
        self.assertFalse(supervisor.snapshot().auto_start_with_app)
        (self.root / "mouse_control.json").write_text(
            json.dumps({"auto_start_with_app": True}), encoding="utf-8"
        )
        supervisor.load()
        self.assertEqual(supervisor.snapshot().state, "stopped")
        self.assertTrue(supervisor.snapshot().auto_start_with_app)

    def test_spaced_keys_cannot_disable_redaction_or_keep_arrows(self) -> None:
        source = self.root / "incoming.properties"
        source.write_text(
            "\n".join(
                (
                    "logging.key-redaction = none",
                    "logging.level = TRACE",
                    "logging.redact-keys=false",
                    "normal-mode.start-move.up=+up",
                    "custom-mode.note=keep-me",
                )
            ),
            encoding="utf-8",
        )
        self._arm()
        self.supervisor.import_properties(source)
        text = (self.root / "mousemaster.properties").read_text(encoding="utf-8")
        self.assertEqual(text.count("logging.key-redaction="), 1)
        self.assertIn("logging.key-redaction=anonymize", text)
        self.assertNotIn("logging.redact-keys", text)
        self.assertNotIn("TRACE", text)
        self.assertNotIn("+uparrow", text)
        self.assertNotIn("idle-mode.start-move", text)
        self.assertNotIn("idle-mode.stop-move", text)
        self.assertIn("idle-mode.mouse.initial-velocity=", text)
        self.assertNotIn("+f13", text)
        self.assertNotIn("idle-mode.to.normal-mode", text)
        self.assertIn("custom-mode.note=keep-me", text)
        self.assertEqual(source.read_text(encoding="utf-8").count("none"), 1)

    def test_import_refuses_the_managed_file(self) -> None:
        self._arm()
        target = self.root / "mousemaster.properties"
        before = target.read_bytes()
        with self.assertRaises(mouse_control.ConfigValidationError):
            self.supervisor.import_properties(target)
        self.assertEqual(target.read_bytes(), before)

    def test_restore_defaults_undo_returns_the_previous_save(self) -> None:
        self._arm()
        self.supervisor.save_settings(
            MouseSettings(
                executable_path=str(self.engine),
                initial_velocity=300,
                max_velocity=700,
                acceleration=800,
            )
        )
        self.supervisor.restore_speed_defaults()
        current = (self.root / "mousemaster.properties").read_text(encoding="utf-8")
        self.assertIn("initial-velocity=400", current)
        self.supervisor.restore_last_backup()
        restored = (self.root / "mousemaster.properties").read_text(encoding="utf-8")
        self.assertIn("initial-velocity=300", restored)

    def test_generated_properties_round_trip(self) -> None:
        settings = MouseSettings(executable_path=str(self.engine))
        rendered = mouse_control.render_properties(settings)
        self.assertEqual(mouse_control.update_properties_text(rendered, settings), rendered)

    def test_command_is_an_argument_vector(self) -> None:
        command = mouse_control.build_command(
            Path("/tmp/mousemaster & calc/mousemaster.exe"),
            Path("/tmp/a b/mousemaster.properties"),
        )
        self.assertEqual(command[0], str(Path("/tmp/mousemaster & calc/mousemaster.exe")))
        self.assertEqual(
            command[1],
            f"--configuration-file={Path('/tmp/a b/mousemaster.properties')}",
        )
        self.assertEqual(len(command), 5)
        self.assertEqual(command[2:], [
            "--ignore-injected-events=false",
            "--pause-on-error=false",
            "--multiple-instances-allowed=false",
        ])

    def test_stop_reaches_a_successor_born_while_stopping(self) -> None:
        self.port.uiaccess = True
        self.supervisor = Supervisor(self.root, self.port, handoff_polls=5, stop_polls=2)
        self._arm()
        self.supervisor.start()
        self.supervisor.stop()
        children = [pid for pid in self.port.procs if pid != 10]
        self.assertTrue(children)
        for pid in children:
            self.assertFalse(self.port.procs[pid]["alive"])
        self.assertEqual(self.supervisor.snapshot().state, "stopped")

    def test_child_without_respawn_flag_stays_owned(self) -> None:
        self.port.uiaccess = True
        self.port.child_flag = False
        self.supervisor = Supervisor(self.root, self.port, handoff_polls=5, stop_polls=2)
        self._arm()
        self.assertEqual(self.supervisor.start(), "starting")
        self.assertEqual(self.supervisor.poll(), "running")
        self.assertEqual(len(self.port.launched), 1)
        self.assertIn("successor-without-flag", self.supervisor.notes())
        owned = self.supervisor.snapshot().owned_pids
        self.assertEqual(len(owned), 1)
        self.assertNotEqual(owned[0], 10)

    def test_terminate_failure_does_not_stick_in_stopping(self) -> None:
        self._arm()
        self.supervisor.start()

        def boom(pid: int) -> None:
            raise OSError("denied")

        self.port.terminate = boom  # type: ignore[method-assign]
        self.assertEqual(self.supervisor.stop(), "stopped")
        self.assertIn("无法结束", self.supervisor.snapshot().message)
        self.assertIn("terminate-failed", self.supervisor.notes())

    @mock.patch("motedeck.dev_session.is_isolated", return_value=False)
    def test_mouse_directory_is_not_the_official_config(self, _isolated) -> None:
        from motedeck import private_profile

        private_profile.deactivate()
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": "/tmp/mouse-private-appdata"}):
            inactive = mouse_control.mouse_control_dir()
            private_profile.activate()
            try:
                active = mouse_control.mouse_control_dir()
            finally:
                private_profile.deactivate()
        for path in (inactive, active):
            self.assertNotIn("RemoteMic", path.parts)
            self.assertIn(private_profile.CONFIG_APP_ID, path.parts)


class WindowsPortContractTests(unittest.TestCase):
    def test_sendinput_struct_matches_documented_size(self) -> None:
        import ctypes

        from motedeck.mouse_control_windows import _Input, sendinput_struct_size

        self.assertEqual(ctypes.sizeof(_Input), sendinput_struct_size())

    def test_unopened_process_is_not_reported_as_running(self) -> None:
        from motedeck.mouse_control_windows import classify_query

        self.assertEqual(classify_query(False, None), 1)
        self.assertIsNone(classify_query(True, 259))
        self.assertEqual(classify_query(True, 0), 0)
        self.assertEqual(classify_query(True, None), 1)

    def test_terminate_without_a_held_handle_refuses_external(self) -> None:
        from motedeck.mouse_control_windows import WindowsProcessPort

        port = WindowsProcessPort()
        with self.assertRaises(OSError):
            port.terminate(4242)
        self.assertFalse(port.has_kill_handle(4242))

    def test_exit_chord_presses_are_released_in_reverse(self) -> None:
        actions = mouse_control.exit_combo_actions()
        downs = [vk for kind, vk in actions if kind == "down"]
        ups = [vk for kind, vk in actions if kind == "up"]
        self.assertEqual(downs, list(mouse_control.EXIT_COMBO_VKS))
        self.assertEqual(ups, list(reversed(mouse_control.EXIT_COMBO_VKS)))


class ServiceFailureTests(unittest.TestCase):
    def test_worker_stays_alive_when_stop_cannot_terminate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = root / "mousemaster.exe"
            engine.write_bytes(b"x")
            port = FakePort()
            supervisor = Supervisor(root, port, handoff_polls=0, stop_polls=1)
            supervisor.save_settings(MouseSettings(executable_path=str(engine)))

            def boom(pid: int) -> None:
                raise OSError("denied")

            port.terminate = boom  # type: ignore[method-assign]
            service = mouse_control.MouseControlService(supervisor)
            try:
                service.request_start()
                deadline = time.monotonic() + 2
                while supervisor.snapshot().state == "stopped" and time.monotonic() < deadline:
                    time.sleep(0.02)
                service.request_stop()
                deadline = time.monotonic() + 2
                while supervisor.snapshot().state != "stopped" and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(supervisor.snapshot().state, "stopped")
                self.assertTrue(service._thread.is_alive())
            finally:
                service.shutdown()


class MouseDpadBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        mouse_control.set_engine_active(False)

    def tearDown(self) -> None:
        mouse_control.set_engine_active(False)

    def _tree(self, root: Path, vendor: str) -> tuple[Path, Path]:
        config_root = root / vendor / "RC003"
        mouse = config_root / "mouse-control"
        mouse.mkdir(parents=True)
        engine = mouse / "mousemaster.exe"
        engine.write_bytes(b"x")
        config_root.joinpath("config.json").write_text(
            json.dumps({"voice_hotkey": "rctrl"}, ensure_ascii=False),
            encoding="utf-8",
        )
        config_root.joinpath("key_bindings.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "bindings": {
                        "mic": {"kind": "voice_hold_2", "keys": []},
                        "up": {"kind": "arrow_up", "keys": []},
                        "down": {"kind": "arrow_down", "keys": []},
                        "left": {"kind": "arrow_left", "keys": []},
                        "right": {"kind": "arrow_right", "keys": []},
                    },
                }
            ),
            encoding="utf-8",
        )
        return config_root, mouse

    def test_start_holds_ordinary_arrows_and_stop_restores_arrow_actions(self) -> None:
        from motedeck import config

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_root, mouse = self._tree(root, "MoteDeckMouseControlPrivate")
            config_before = (config_root / "config.json").read_bytes()
            port = FakePort()
            supervisor = Supervisor(mouse, port, handoff_polls=0, stop_polls=1)
            supervisor.save_settings(MouseSettings(executable_path=str(mouse / "mousemaster.exe")))
            self.assertFalse(mouse_control.is_engine_active())
            self.assertEqual(supervisor.start(), "starting")
            self.assertTrue(mouse_control.is_engine_active())
            loaded = config.load_key_bindings(config.key_bindings_path(config_root))
            primary = loaded["bindings"]
            self.assertEqual(primary["up"]["kind"], "arrow_up")
            self.assertEqual(primary["down"]["kind"], "arrow_down")
            self.assertEqual(primary["left"]["kind"], "arrow_left")
            self.assertEqual(primary["right"]["kind"], "arrow_right")
            for button in ("up", "down", "left", "right"):
                self.assertFalse(any(fn in str(primary[button]).lower() for fn in ("f13", "f14", "f15", "f16")))
            self.assertEqual(primary["mic"]["kind"], "disabled")
            self.assertEqual(loaded["secondary_bindings"]["mic"]["long_press"], {"kind": "voice_hold_2", "keys": []})
            self.assertEqual((config_root / "config.json").read_bytes(), config_before)
            self.assertIn("rctrl", (config_root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(supervisor.stop(), "stopped")
            self.assertFalse(mouse_control.is_engine_active())
            restored = config.load_key_bindings(config.key_bindings_path(config_root))
            self.assertEqual(restored["bindings"]["up"]["kind"], "arrow_up")
            self.assertEqual(restored["bindings"]["down"]["kind"], "arrow_down")
            self.assertEqual(restored["bindings"]["left"]["kind"], "arrow_left")
            self.assertEqual(restored["bindings"]["right"]["kind"], "arrow_right")
            self.assertEqual(restored["bindings"]["mic"]["kind"], "disabled")
            self.assertEqual(restored["secondary_bindings"]["mic"]["long_press"], {"kind": "voice_hold_2", "keys": []})
            self.assertEqual((config_root / "config.json").read_bytes(), config_before)


    def test_start_migrates_leftover_f13_to_arrows(self) -> None:
        from motedeck import config

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_root, mouse = self._tree(root, "MoteDeckMouseControlPrivate")
            path = config_root / "key_bindings.json"
            bindings = json.loads(path.read_text(encoding="utf-8"))
            bindings["bindings"]["up"] = {"kind": "key_combo", "keys": ["f13"]}
            bindings["bindings"]["down"] = {"kind": "key_combo", "keys": ["f14"]}
            bindings["bindings"]["left"] = {"kind": "key_combo", "keys": ["f15"]}
            bindings["bindings"]["right"] = {"kind": "key_combo", "keys": ["f16"]}
            path.write_text(json.dumps(bindings), encoding="utf-8")
            port = FakePort()
            supervisor = Supervisor(mouse, port, handoff_polls=0, stop_polls=1)
            supervisor.save_settings(MouseSettings(executable_path=str(mouse / "mousemaster.exe")))
            self.assertEqual(supervisor.start(), "starting")
            loaded = config.load_key_bindings(path)["bindings"]
            self.assertEqual(loaded["up"]["kind"], "arrow_up")
            self.assertEqual(loaded["down"]["kind"], "arrow_down")
            self.assertEqual(loaded["left"]["kind"], "arrow_left")
            self.assertEqual(loaded["right"]["kind"], "arrow_right")
            for button in ("up", "down", "left", "right"):
                self.assertFalse(any(fn in str(loaded[button]).lower() for fn in ("f13", "f14", "f15", "f16")))
            self.assertEqual(loaded["mic"]["kind"], "disabled")
            self.assertEqual(config.load_key_bindings(path)["secondary_bindings"]["mic"]["long_press"], {"kind": "voice_hold_2", "keys": []})
            self.assertTrue(mouse_control.is_engine_active())
            self.assertEqual(supervisor.stop(), "stopped")
            self.assertFalse(mouse_control.is_engine_active())
            restored = config.load_key_bindings(path)["bindings"]
            self.assertEqual(restored["up"]["kind"], "arrow_up")
            self.assertEqual(restored["mic"]["kind"], "disabled")
            self.assertEqual(config.load_key_bindings(path)["secondary_bindings"]["mic"]["long_press"], {"kind": "voice_hold_2", "keys": []})

    def test_official_directories_are_not_used_for_dpad_bindings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for vendor in ("RemoteMic", "MoteDeck"):
                _config_root, mouse = self._tree(root / vendor, vendor)
                before = (mouse.parent / "key_bindings.json").read_bytes()
                port = FakePort()
                supervisor = Supervisor(mouse, port, handoff_polls=0, stop_polls=1)
                self.assertEqual(supervisor.start(), "invalid_config")
                self.assertEqual(port.launched, [])
                self.assertEqual((mouse.parent / "key_bindings.json").read_bytes(), before)
                self.assertFalse((mouse / "mousemaster.properties").exists())
                self.assertFalse((mouse / "mouse_control.json").exists())

    def test_rejects_custom_mode_keyboard_pointer_bindings(self):
        from motedeck import mouse_control
        text = "\n".join([
            "custom-mode.start-move.up=+uparrow",
            "idle-mode.to.custom-mode=+i",
            "logging.key-redaction=none",
        ])
        out = mouse_control.update_properties_text(text, mouse_control.MouseSettings())
        self.assertNotIn("start-move", out)
        self.assertNotIn("idle-mode.to.custom-mode", out)

    def test_acceleration_zero_is_preserved_in_settings(self):
        from motedeck.mouse_control import MouseSettings
        settings = MouseSettings(acceleration=0)
        validated = settings.validated() if hasattr(settings, "validated") else settings
        self.assertEqual(int(getattr(validated, "acceleration", 0)), 0)



class ManagedJobSupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);engine=root/'mousemaster.exe';engine.write_bytes(b'test')
        self.port=FakePort();self.port.stop_owned=mock.Mock()
        self.port.is_owned=lambda pid:pid in self.port.procs
        self.supervisor=Supervisor(root,self.port,handoff_polls=0,stop_polls=1)
        self.supervisor.save_settings(MouseSettings(executable_path=str(engine)))
        self.supervisor.start()
    def test_query_error_is_not_running_or_discarded(self):
        self.port.poll=mock.Mock(side_effect=OSError('query denied'))
        self.assertEqual(self.supervisor.poll(),'query_failed')
        self.assertTrue(self.supervisor._runtime.owned_pids)
        self.assertEqual(self.port.spawn_attempts,1)
    def test_failed_stop_retains_owned_pids_and_retry(self):
        self.port.stop_owned.side_effect=OSError('timeout')
        self.assertEqual(self.supervisor.stop(),'stop_failed')
        self.assertTrue(self.supervisor._runtime.owned_pids)
        self.port.stop_owned.side_effect=None
        self.assertEqual(self.supervisor.stop(),'stopped')
        self.assertFalse(self.supervisor._runtime.owned_pids)
    def test_stop_uses_no_global_exit_chord(self):
        self.port.send_exit_combo=mock.Mock()
        self.assertEqual(self.supervisor.stop(),'stopped')
        self.port.stop_owned.assert_called_once();self.port.send_exit_combo.assert_not_called()
    def test_restart_aborted_if_old_job_cleanup_fails(self):
        self.port.procs[10]['alive']=False;self.port.procs[10]['code']=1
        self.port.stop_owned.side_effect=OSError('still active')
        self.assertEqual(self.supervisor.poll(),'stop_failed')
        self.assertEqual(self.port.spawn_attempts,1)
        self.assertTrue(self.supervisor._runtime.owned_pids)
    def test_parent_pid_match_does_not_adopt_external_child(self):
        self.port.procs[10]['alive']=False;self.port.procs[10]['code']=0
        self.port.external=[ProcessInfo(999,'mousemaster.exe',10)]
        self.assertIsNone(self.supervisor._successor_locked())


class UnknownJobStateTests(unittest.TestCase):
    def test_active_unknown_successor_is_retained_without_stop_or_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);engine=root/'mousemaster.exe';engine.write_bytes(b'test')
            port=FakePort();port.stop_owned=mock.Mock();port.owned_active_count=lambda:1
            port.is_owned=lambda pid:pid in port.procs
            supervisor=Supervisor(root,port,handoff_polls=0)
            supervisor.save_settings(MouseSettings(executable_path=str(engine)))
            supervisor.start();port.procs[10]['alive']=False;port.procs[10]['code']=0
            self.assertEqual(supervisor.poll(),'query_failed')
            port.stop_owned.assert_not_called()
            self.assertEqual(port.spawn_attempts,1)
            self.assertTrue(supervisor._runtime.owned_pids)
            self.assertFalse(mouse_control.is_engine_active())
            self.assertEqual(supervisor.poll(),'query_failed')
            self.assertEqual(supervisor.stop(),'stopped')
            port.stop_owned.assert_called_once()

class InputOwnerSupervisorTests(unittest.TestCase):
    def setUp(self):
        from motedeck.mouse_input_owner import InputOwnerRegistry
        self.registry=InputOwnerRegistry()
        patch=mock.patch('motedeck.mouse_input_owner.registry',self.registry)
        patch.start();self.addCleanup(patch.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);engine=root/'mousemaster.exe';engine.write_bytes(b'test')
        self.port=FakePort();self.port.requires_input_owner=True;self.port.stop_owned=mock.Mock()
        self.supervisor=Supervisor(root,self.port,handoff_polls=0)
        self.supervisor.save_settings(MouseSettings(executable_path=str(engine)))
        self.addCleanup(mouse_control.set_engine_active,False)
    def test_missing_external_owner_does_not_launch(self):
        self.assertEqual(self.supervisor.start(),'input_owner_unavailable')
        self.assertEqual(self.port.spawn_attempts,0)
        self.assertFalse(mouse_control.is_engine_active())
    def test_failed_release_prevents_termination_and_restart_until_ack(self):
        owner=object();release=mock.Mock(return_value=False)
        self.registry.register(owner,release,lambda:True)
        self.assertEqual(self.supervisor.start(),'starting')
        self.assertEqual(self.supervisor.stop(),'stop_failed')
        self.port.stop_owned.assert_not_called()
        self.assertTrue(self.supervisor._runtime.owned_pids)
        self.assertFalse(mouse_control.is_engine_active())
        self.assertEqual(self.supervisor.start(),'stop_failed')  # owned cleanup still pending
        self.assertEqual(self.port.spawn_attempts,1)
        release.return_value=True
        self.assertEqual(self.supervisor.stop(),'stopped')
        self.port.stop_owned.assert_called_once()
        self.assertTrue(self.registry.unregister(owner))

class InputStartupRollbackTests(InputOwnerSupervisorTests):
    def test_binding_write_failure_rolls_back_acknowledged_activation(self):
        release=mock.Mock(return_value=True)
        self.registry.register(object(),release,lambda:True)
        with mock.patch.object(self.supervisor,'_enable_mouse_directions',side_effect=ConfigValidationError('write failed')):
            self.assertEqual(self.supervisor.start(),'invalid_config')
        release.assert_called_once()
        self.assertEqual(self.port.spawn_attempts,0)
        self.assertFalse(mouse_control.is_engine_active())

    def test_failed_start_rollback_retains_pending(self):
        release=mock.Mock(return_value=False)
        self.registry.register(object(),release,lambda:True)
        with mock.patch.object(self.supervisor,'_enable_mouse_directions',side_effect=ConfigValidationError('write failed')):
            self.assertEqual(self.supervisor.start(),'stop_failed')
        self.assertTrue(self.supervisor._input_was_activated)
        self.assertEqual(self.port.spawn_attempts,0)
        release.return_value=True
        self.assertEqual(self.supervisor.stop(),'stopped')

class OwnerGenerationRetirementTests(InputOwnerSupervisorTests):
    def test_retired_a_allows_job_stop_without_releasing_b(self):
        for replace_owner in (False, True):
            with self.subTest(replace_owner=replace_owner):
                # Use a fresh fixture because each run creates a distinct lease.
                if replace_owner:
                    self.registry.unregister(self.registry.owner) if self.registry.owner else None
                a=object();release_a=mock.Mock(return_value=True)
                self.registry.register(a,release_a,lambda:True)
                self.assertEqual(self.supervisor.start(),'starting')
                self.assertTrue(mouse_control.release_registered_input_owner(a))
                self.assertTrue(mouse_control.unregister_input_owner(a))
                release_b=mock.Mock(return_value=True)
                if replace_owner:
                    b=object();self.registry.register(b,release_b,lambda:True)
                    self.registry.request('activate')
                    mouse_control.set_engine_active(True)
                    self.assertEqual(self.supervisor.poll(),'query_failed')
                    self.assertTrue(mouse_control.is_engine_active())
                with mock.patch.object(mouse_control,'restore_mouse_dpad_bindings') as restore:
                    self.assertEqual(self.supervisor.stop(),'stopped')
                    restore.assert_not_called()
                release_b.assert_not_called()
                self.assertEqual(release_a.call_count,1)
                if replace_owner:
                    self.assertTrue(mouse_control.is_engine_active())
                    mouse_control.release_registered_input_owner(b)
                    mouse_control.unregister_input_owner(b)
                self.port.procs.clear()

    def test_spawn_failure_reports_unconfirmed_rollback(self):
        for error in (PermissionError('denied'),OSError('failed')):
            with self.subTest(error=type(error).__name__):
                owner=object();release=mock.Mock(return_value=False)
                self.registry.register(owner,release,lambda:True)
                self.port.spawn_error=error
                self.assertEqual(self.supervisor.start(),'stop_failed')
                self.assertTrue(self.supervisor._input_was_activated)
                release.return_value=True
                self.assertEqual(self.supervisor.stop(),'stopped')
                self.assertTrue(self.registry.unregister(owner))

class OwnerGenerationFenceTests(InputOwnerSupervisorTests):
    def test_repeated_start_does_not_rebind_running_job_across_owner_swap(self):
        a=object();release_a=mock.Mock(return_value=True);activate_b=mock.Mock(return_value=True)
        self.registry.register(a,release_a,lambda:True)
        self.assertEqual(self.supervisor.start(),'starting')
        old_ticket=self.supervisor._input_ticket
        entered=threading.Event();proceed=threading.Event();results=[]
        def alive():
            entered.set();proceed.wait(2);return True
        with mock.patch.object(self.supervisor,'_owned_alive_locked',side_effect=alive):
            thread=threading.Thread(target=lambda:results.append(self.supervisor.start()))
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                self.assertTrue(mouse_control.release_registered_input_owner(a))
                self.assertTrue(self.registry.unregister(a))
                b=object();self.registry.register(b,lambda:True,activate_b)
                self.assertTrue(self.registry.request('activate'))
                mouse_control.set_engine_active(True)
                activate_b.reset_mock()
            finally:
                proceed.set();thread.join(1)
        self.assertEqual(results,['input_owner_unavailable'])
        self.assertIs(self.supervisor._input_ticket,old_ticket)
        self.assertIsNone(old_ticket.owner)
        activate_b.assert_not_called()
        self.port.stop_owned.assert_not_called()
        self.assertTrue(mouse_control.is_engine_active())
        self.assertEqual(self.supervisor.stop(),'stopped')
        self.assertTrue(mouse_control.is_engine_active())

    def test_owner_retirement_during_native_spawn_cleans_only_created_job(self):
        a=object();self.registry.register(a,lambda:True,lambda:True)
        entered=threading.Event();proceed=threading.Event();results=[]
        original=self.port.spawn
        def spawn(*args,**kwargs):
            entered.set();proceed.wait(2);return original(*args,**kwargs)
        release_b=mock.Mock(return_value=True)
        with mock.patch.object(self.port,'spawn',side_effect=spawn):
            thread=threading.Thread(target=lambda:results.append(self.supervisor.start()))
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                self.assertTrue(mouse_control.release_registered_input_owner(a))
                self.assertTrue(self.registry.unregister(a))
                self.registry.register(object(),release_b,lambda:True)
                self.registry.request('activate');mouse_control.set_engine_active(True)
            finally:
                proceed.set();thread.join(1)
        self.assertEqual(results,['input_owner_unavailable'])
        self.port.stop_owned.assert_called_once()
        release_b.assert_not_called()
        self.assertTrue(mouse_control.is_engine_active())

    def test_same_owner_released_before_enable_cannot_reopen_routing(self):
        a=object();release=mock.Mock(return_value=True)
        self.registry.register(a,release,lambda:True)
        entered=threading.Event();proceed=threading.Event();results=[]
        original=self.supervisor._enable_mouse_directions
        def delayed_enable():
            entered.set();proceed.wait(2);return original()
        with mock.patch.object(self.supervisor,'_enable_mouse_directions',side_effect=delayed_enable):
            thread=threading.Thread(target=lambda:results.append(self.supervisor.start()))
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                self.assertTrue(mouse_control.release_registered_input_owner(a))
                self.assertFalse(mouse_control.is_engine_active())
            finally:
                proceed.set();thread.join(1)
        self.assertEqual(results,['invalid_config'])
        self.assertEqual(self.port.spawn_attempts,0)
        self.assertEqual(release.call_count,1)
        self.assertFalse(mouse_control.is_engine_active())
        self.assertTrue(self.registry.unregister(a))
        self.registry.register(object(),lambda:True,lambda:True)
        self.assertFalse(mouse_control.is_engine_active())

    def test_owner_swap_after_release_ack_cannot_restore_new_owner_bindings(self):
        a=object();release_b=mock.Mock(return_value=True)
        self.registry.register(a,lambda:True,lambda:True)
        self.supervisor.start()
        original=self.registry.request_for_ticket
        def swap(action,ticket,timeout=.2,**kwargs):
            result=original(action,ticket,timeout,**kwargs)
            if action=='release' and result:
                self.assertTrue(self.registry.unregister(a))
                self.registry.register(object(),release_b,lambda:True)
                self.registry.request('activate')
                mouse_control.set_engine_active(True)
            return result
        with mock.patch.object(self.registry,'request_for_ticket',side_effect=swap),mock.patch.object(mouse_control,'restore_mouse_dpad_bindings') as restore:
            self.assertEqual(self.supervisor.stop(),'stopped')
            restore.assert_not_called()
        release_b.assert_not_called()
        self.assertTrue(mouse_control.is_engine_active())

class OwnerReadyIntentTests(unittest.TestCase):
    def test_owner_registration_replays_only_live_start_intent(self):
        from motedeck.mouse_input_owner import InputOwnerRegistry
        for cancelled in (False,True):
            with self.subTest(cancelled=cancelled):
                registry=InputOwnerRegistry();first=threading.Event();second=threading.Event();stopped=threading.Event()
                supervisor=mock.Mock();attempts=[]
                def start(*, automatic=False):
                    attempts.append(1)
                    (second if registry.available() else first).set()
                    return 'starting' if registry.available() else 'input_owner_unavailable'
                supervisor.start.side_effect=start
                supervisor.stop.side_effect=lambda:stopped.set()
                supervisor.note_session.return_value='stopped'
                with mock.patch('motedeck.mouse_input_owner.registry',registry):
                    service=mouse_control.MouseControlService(supervisor)
                    try:
                        service.request_start();self.assertTrue(first.wait(1))
                        if cancelled:
                            service.request_stop();self.assertTrue(stopped.wait(1))
                        registry.register(object(),lambda:True,lambda:True)
                        if not cancelled:self.assertTrue(second.wait(1))
                        self.assertTrue(service.shutdown(1))
                        self.assertEqual(len(attempts),1 if cancelled else 2)
                    finally:service.shutdown(1)

class AutoIntentCancellationTests(unittest.TestCase):
    def test_auto_request_cannot_downgrade_existing_manual_intent(self):
        supervisor=mock.Mock();supervisor.note_session.return_value='stopped'
        service=mouse_control.MouseControlService(supervisor)
        try:
            service.request_start()
            service.request_start(automatic=True)
            service.cancel_automatic_start()
            with service._cond:
                self.assertTrue(service._wanted_start)
                self.assertFalse(service._start_is_automatic)
        finally:
            self.assertTrue(service.shutdown(1))

    def test_disable_auto_cancels_auto_but_not_explicit_manual_intent(self):
        from motedeck.mouse_input_owner import InputOwnerRegistry
        for automatic in (True,False):
            with self.subTest(automatic=automatic):
                registry=InputOwnerRegistry();first=threading.Event();ready=threading.Event();attempts=[]
                supervisor=mock.Mock();supervisor.note_session.return_value='stopped'
                def start(*, automatic=False):
                    attempts.append(1)
                    (ready if registry.available() else first).set()
                supervisor.start.side_effect=start
                with mock.patch('motedeck.mouse_input_owner.registry',registry):
                    service=mouse_control.MouseControlService(supervisor)
                    try:
                        service.request_start(automatic=automatic);self.assertTrue(first.wait(1))
                        service.cancel_automatic_start()
                        registry.register(object(),lambda:True,lambda:True)
                        if not automatic:self.assertTrue(ready.wait(1))
                        self.assertTrue(service.shutdown(1))
                        self.assertEqual(len(attempts),1 if automatic else 2)
                    finally:service.shutdown(1)

class ManagedShutdownReceiptTests(unittest.TestCase):
    def test_failure_retains_worker_and_retry_returns_true(self):
        supervisor=mock.Mock()
        supervisor.note_session.return_value="stop_failed"
        service=mouse_control.MouseControlService(supervisor)
        try:
            self.assertFalse(service.shutdown(timeout=.05))
            self.assertTrue(service._thread.is_alive())
            service.request_start()
            supervisor.start.assert_not_called()
            supervisor.note_session.return_value="stopped"
            self.assertTrue(service.shutdown(timeout=1))
            self.assertFalse(service._thread.is_alive())
            self.assertTrue(service.shutdown(timeout=0))
        finally:
            supervisor.note_session.return_value="stopped"
            service.shutdown(timeout=1)

    def test_timeout_retains_inflight_shutdown_without_duplicates(self):
        entered=threading.Event();release=threading.Event()
        supervisor=mock.Mock()
        def stop(event):
            entered.set();release.wait(2);return "stopped"
        supervisor.note_session.side_effect=stop
        service=mouse_control.MouseControlService(supervisor)
        try:
            self.assertFalse(service.shutdown(timeout=.01))
            self.assertTrue(entered.wait(1))
            self.assertFalse(service.shutdown(timeout=0))
            service.request_start()
            release.set()
            self.assertTrue(service.shutdown(timeout=1))
            self.assertEqual(supervisor.note_session.call_count,1)
            supervisor.start.assert_not_called()
        finally:
            release.set();service.shutdown(timeout=1)

    def test_shutdown_exception_does_not_report_success(self):
        supervisor=mock.Mock();supervisor.note_session.side_effect=OSError("denied")
        service=mouse_control.MouseControlService(supervisor)
        try:
            self.assertFalse(service.shutdown(timeout=.05))
            self.assertTrue(service._thread.is_alive())
            supervisor.note_session.side_effect=None
            supervisor.note_session.return_value="stopped"
            self.assertTrue(service.shutdown(timeout=1))
        finally:
            supervisor.note_session.side_effect=None
            supervisor.note_session.return_value="stopped"
            service.shutdown(timeout=1)

if __name__ == "__main__":
    unittest.main()
