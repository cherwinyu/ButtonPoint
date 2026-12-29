"""ButtonPoint macOS desktop application entrypoint and menubar shell.

Launches the real shared ButtonPoint Qt Quick/QML settings and control window
(``motedeck.qt_settings_app.run_settings_window``) and attaches the macOS
menubar status item (``QSystemTrayIcon`` with 4-state monochrome template SVG
icons backed by ``MacOSHostCoordinator``).

PySide6 is imported lazily inside runtime functions so pure-Python tests can
import this module without Qt installed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from motedeck import __version__ as MOTEDECK_VERSION
from motedeck import config as motedeck_config
from motedeck.platform_contracts import (
    ContractError,
    MockAudioRouteBackend,
    MockInputBackend,
    PermissionStatus,
)

from .audio_route import BlackHoleAudioRouteBackend
from .input_backend import MacOSInputBackend
from .menubar_controller import (
    MacOSHostCoordinator,
    MenubarState,
    PRIVACY_ACCESSIBILITY_URL,
)

MENUBAR_STATES = ("idle", "active", "attention", "stopped")

_STATE_LABELS: Dict[MenubarState, str] = {
    MenubarState.IDLE: "ButtonPoint · 空闲（等待连接）",
    MenubarState.ACTIVE: "ButtonPoint · 已连接活动会话",
    MenubarState.ATTENTION: "ButtonPoint · 待处理（检查权限或恢复状态）",
    MenubarState.STOPPED: "ButtonPoint · 已急停（输入已释放）",
}


def status_label_for_state(
    state: MenubarState,
    *,
    dirty_detected: bool = False,
    ready_for_control: bool = True,
) -> str:
    if state is MenubarState.ATTENTION:
        if dirty_detected:
            return "ButtonPoint · 上次异常退出（需确认后启用）"
        if not ready_for_control:
            return "ButtonPoint · 待授予输入控制权限"
    return _STATE_LABELS.get(state, f"ButtonPoint · {state.value}")


def resolve_menubar_icon_dir() -> Optional[Path]:
    """Locate bundled or source menubar 4-state monochrome SVG assets."""
    candidates: List[Path] = []
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        meipass = Path(frozen_root)
        candidates.append(meipass / "menubar")
        candidates.append(meipass.parent / "Resources" / "menubar")
    exe_dir = Path(sys.executable).resolve().parent
    candidates.append(exe_dir.parent / "Resources" / "menubar")
    here = Path(__file__).resolve()
    # Unfrozen bundle: Contents/Resources/python/buttonpoint_macos/macos_app.py
    if len(here.parents) > 2:
        candidates.append(here.parents[2] / "menubar")
    # Source checkout: apps/macos/src/buttonpoint_macos/macos_app.py -> repo root
    if len(here.parents) > 4:
        candidates.append(here.parents[4] / "skin-spec" / "apple-assets" / "menubar")

    for candidate in candidates:
        if candidate.is_dir() and (candidate / "buttonpoint-menubar-idle.svg").is_file():
            return candidate
    return None


def menubar_icon_path(state: MenubarState, icon_dir: Optional[Path] = None) -> Optional[Path]:
    base = icon_dir if icon_dir is not None else resolve_menubar_icon_dir()
    if base is None:
        return None
    target = base / f"buttonpoint-menubar-{state.value}.svg"
    return target if target.is_file() else None


def _build_default_coordinator(state_dir: Path) -> MacOSHostCoordinator:
    disable_live = os.environ.get("RC003_DISABLE_LIVE_INPUT") == "1" or sys.platform != "darwin"
    if disable_live:
        input_backend = MockInputBackend(
            permissions=PermissionStatus(
                accessibility_override=True,
                input_monitoring=True,
                bluetooth=False,
            )
        )
        audio_backend = MockAudioRouteBackend(available=False)
    else:
        input_backend = MacOSInputBackend()
        audio_backend = BlackHoleAudioRouteBackend()
    return MacOSHostCoordinator(
        state_dir=state_dir,
        input_backend=input_backend,
        audio_backend=audio_backend,
    )


def open_macos_privacy_settings(url: str = PRIVACY_ACCESSIBILITY_URL) -> bool:
    if sys.platform != "darwin" or os.environ.get("RC003_DISABLE_LIVE_INPUT") == "1":
        return False
    try:
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


class MacOSMenubarShell:
    """Qt menubar (QSystemTrayIcon) bridge for ``MacOSHostCoordinator``."""

    def __init__(
        self,
        app: Any,
        root_window: Any,
        controller: Any,
        *,
        coordinator: Optional[MacOSHostCoordinator] = None,
        icon_dir: Optional[Path] = None,
    ) -> None:
        from PySide6.QtGui import QAction, QIcon, QKeySequence
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon

        self._app = app
        self._root_window = root_window
        self._controller = controller
        self._QIcon = QIcon
        self._icon_dir = icon_dir if icon_dir is not None else resolve_menubar_icon_dir()
        state_dir = motedeck_config.config_root() / "macos-host"
        self.coordinator = coordinator or _build_default_coordinator(state_dir)

        self.tray = QSystemTrayIcon(app)
        self.menu = QMenu()

        self.status_action = QAction("", self.menu)
        self.status_action.setEnabled(False)
        self.menu.addAction(self.status_action)
        self.menu.addSeparator()

        self.emergency_stop_action = QAction("立即急停（Emergency Stop）", self.menu)
        self.emergency_stop_action.setShortcut(QKeySequence("Ctrl+Shift+."))
        self.emergency_stop_action.triggered.connect(self._handle_emergency_stop)
        self.menu.addAction(self.emergency_stop_action)

        self.receiver_toggle_action = QAction("开启手机接收端", self.menu)
        self.receiver_toggle_action.triggered.connect(self._handle_toggle_receiver)
        self.menu.addAction(self.receiver_toggle_action)

        self.permissions_action = QAction("权限状态检查…", self.menu)
        self.permissions_action.triggered.connect(self._handle_permissions)
        self.menu.addAction(self.permissions_action)

        self.menu.addSeparator()

        self.open_window_action = QAction("打开 ButtonPoint 主窗口", self.menu)
        self.open_window_action.triggered.connect(self.show_main_window)
        self.menu.addAction(self.open_window_action)

        self.quit_action = QAction("退出 ButtonPoint", self.menu)
        self.quit_action.setShortcut(QKeySequence("Ctrl+Q"))
        self.quit_action.triggered.connect(self._handle_quit)
        self.menu.addAction(self.quit_action)

        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._handle_tray_activated)
        self.refresh()

        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

        about_to_quit = getattr(app, "aboutToQuit", None)
        if about_to_quit is not None:
            about_to_quit.connect(self.shutdown)

    def _load_state_icon(self, state: MenubarState) -> tuple[Any, Optional[Path]]:
        path = menubar_icon_path(state, self._icon_dir)
        icon = self._QIcon(str(path)) if path is not None else self._QIcon()
        set_mask = getattr(icon, "setIsMask", None)
        if callable(set_mask):
            set_mask(True)
        return icon, path

    def refresh(self) -> MenubarState:
        state = self.coordinator.menubar_state()
        card = self.coordinator.permission_card()
        label = status_label_for_state(
            state,
            dirty_detected=self.coordinator.dirty_detected_on_boot,
            ready_for_control=card.ready_for_control,
        )
        self.status_action.setText(label)
        self.tray.setToolTip(label)
        icon, self._current_icon_path = self._load_state_icon(state)
        self.tray.setIcon(icon)

        self.emergency_stop_action.setEnabled(
            self.coordinator.receiver_enabled or state is MenubarState.ACTIVE
        )
        if self.coordinator.dirty_detected_on_boot:
            self.receiver_toggle_action.setText("确认异常退出并恢复接收")
        elif self.coordinator.receiver_enabled:
            self.receiver_toggle_action.setText("暂停手机接收端")
        else:
            self.receiver_toggle_action.setText("开启手机接收端")
        self.permissions_action.setText(
            "权限状态检查（已就绪）" if card.ready_for_control else "权限状态检查（需授权）…"
        )
        return state

    def show_main_window(self) -> None:
        if self._root_window is None:
            return
        for method_name in ("showNormal", "raise_", "requestActivate"):
            method = getattr(self._root_window, method_name, None)
            if callable(method):
                method()

    def _handle_tray_activated(self, reason: Any) -> None:
        from PySide6.QtWidgets import QSystemTrayIcon

        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_main_window()

    def _handle_emergency_stop(self) -> None:
        self.coordinator.emergency_stop()
        self.refresh()

    def _handle_toggle_receiver(self) -> None:
        if self.coordinator.dirty_detected_on_boot:
            self.coordinator.acknowledge_dirty_shutdown()
            self.refresh()
            return
        if self.coordinator.receiver_enabled:
            self.coordinator.clean_shutdown()
            self.refresh()
            return
        try:
            self.coordinator.enable_receiver()
        except ContractError:
            self.show_main_window()
        self.refresh()

    def _handle_permissions(self) -> None:
        self.show_main_window()
        card = self.coordinator.permission_card()
        if not card.ready_for_control and card.control.settings_url:
            open_macos_privacy_settings(card.control.settings_url)
        self.refresh()

    def _handle_quit(self) -> None:
        self.shutdown()
        req_exit = getattr(self._controller, "requestApplicationExit", None)
        if callable(req_exit):
            req_exit()
        else:
            self._app.quit()

    def shutdown(self) -> None:
        try:
            self.coordinator.clean_shutdown()
        except Exception:
            pass
        try:
            self.tray.hide()
        except Exception:
            pass

    def summary(self) -> Dict[str, Any]:
        state = self.coordinator.menubar_state()
        card = self.coordinator.permission_card()
        icon_path = getattr(self, "_current_icon_path", None)
        return {
            "menubar_state": state.value,
            "menubar_icon_path": str(icon_path) if icon_path is not None else "",
            "menubar_icon_exists": bool(icon_path is not None and icon_path.is_file()),
            "menubar_actions": [
                action.text()
                for action in self.menu.actions()
                if not action.isSeparator() and action.text()
            ],
            "permission_card": {
                "ready_for_control": card.ready_for_control,
                "control": card.control.status,
                "input_monitoring": card.input_monitoring.status,
                "bluetooth": card.bluetooth.status,
                "audio_route": card.audio_route.status,
            },
        }


def build_install_control(
    *,
    smoke_launch: bool = False,
    smoke_report_path: Optional[Path] = None,
    smoke_screenshot_path: Optional[Path] = None,
    smoke_delay_ms: int = 400,
):
    """Build the ``install_control`` callback passed to ``run_settings_window``."""

    def _install(app: Any, root_window: Any, controller: Any) -> MacOSMenubarShell:
        shell = MacOSMenubarShell(app, root_window, controller)
        if smoke_launch:
            from PySide6.QtCore import QTimer

            def _complete_smoke() -> None:
                title = ""
                title_getter = getattr(root_window, "title", None)
                if callable(title_getter):
                    title = str(title_getter())
                elif hasattr(root_window, "property"):
                    title = str(root_window.property("title") or "")
                screenshot_saved = False
                screenshot_size = [0, 0]
                if smoke_screenshot_path is not None and root_window is not None:
                    grab = getattr(root_window, "grabWindow", None)
                    if callable(grab):
                        app.processEvents()
                        img = grab()
                        smoke_screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                        if img is not None and not img.isNull():
                            screenshot_saved = bool(img.save(str(smoke_screenshot_path), "PNG"))
                            screenshot_size = [int(img.width()), int(img.height())]
                report = {
                    "app_name": "ButtonPoint",
                    "platform": sys.platform,
                    "frozen": bool(getattr(sys, "frozen", False)),
                    "executable": str(Path(sys.executable).resolve()),
                    "meipass": str(getattr(sys, "_MEIPASS", "")),
                    "motedeck_version": MOTEDECK_VERSION,
                    "qml_loaded": root_window is not None,
                    "window_class": type(root_window).__name__,
                    "window_title": title,
                    "window_visible": bool(
                        root_window.isVisible() if callable(getattr(root_window, "isVisible", None)) else False
                    ),
                    "screenshot_path": str(smoke_screenshot_path) if smoke_screenshot_path is not None else "",
                    "screenshot_saved": screenshot_saved,
                    "screenshot_size_px": screenshot_size,
                    **shell.summary(),
                }
                payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
                if smoke_report_path is not None:
                    smoke_report_path.parent.mkdir(parents=True, exist_ok=True)
                    smoke_report_path.write_text(payload + "\n", encoding="utf-8")
                print(payload, flush=True)
                shell.shutdown()
                req_exit = getattr(controller, "requestApplicationExit", None)
                if callable(req_exit):
                    req_exit()
                QTimer.singleShot(1500, app.quit)

            QTimer.singleShot(max(50, int(smoke_delay_ms)), _complete_smoke)
        return shell

    return _install


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ButtonPoint macOS desktop application")
    parser.add_argument(
        "--background",
        "--start-hidden",
        dest="background",
        action="store_true",
        help="Start hidden in the macOS menubar without showing the main window",
    )
    parser.add_argument(
        "--smoke-launch",
        action="store_true",
        help="Load the real Qt/QML window and menubar, emit JSON verification, then exit",
    )
    parser.add_argument(
        "--smoke-report",
        type=Path,
        default=None,
        help="Optional path to write the --smoke-launch JSON report",
    )
    parser.add_argument(
        "--smoke-screenshot",
        type=Path,
        default=None,
        help="Optional PNG path to save a real Qt/QML main window screenshot during --smoke-launch",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print ButtonPoint version and exit",
    )
    # macOS LaunchServices may pass -psn_* arguments when double-clicked.
    args, _unknown = parser.parse_known_args(list(argv) if argv is not None else None)
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.version:
        print(f"ButtonPoint {MOTEDECK_VERSION}")
        return 0

    smoke_launch = args.smoke_launch or os.environ.get("BUTTONPOINT_MACOS_SMOKE_LAUNCH") == "1"
    smoke_report = args.smoke_report
    if smoke_report is None and os.environ.get("BUTTONPOINT_MACOS_SMOKE_REPORT"):
        smoke_report = Path(os.environ["BUTTONPOINT_MACOS_SMOKE_REPORT"])
    smoke_screenshot = args.smoke_screenshot
    if smoke_screenshot is None and os.environ.get("BUTTONPOINT_MACOS_SMOKE_SCREENSHOT"):
        smoke_screenshot = Path(os.environ["BUTTONPOINT_MACOS_SMOKE_SCREENSHOT"])

    from motedeck import qt_settings_app

    return qt_settings_app.run_settings_window(
        start_hidden=args.background,
        start_bridge=False,
        install_control=build_install_control(
            smoke_launch=smoke_launch,
            smoke_report_path=smoke_report,
            smoke_screenshot_path=smoke_screenshot,
        ),
    )


if __name__ == "__main__":
    raise SystemExit(main())
