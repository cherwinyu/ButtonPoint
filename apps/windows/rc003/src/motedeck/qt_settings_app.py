"""PySide6-Essentials + Qt Quick/QML settings window (XRBM-030/XRBM-031),
replacing the previous Tk view. Every validation/save/launch/log-status
decision below still goes straight through the same pure functions in
``settings_ui.py`` - this module only bridges them to QML via a
`QAbstractListModel` (``ButtonMappingModel``) and two `QObject`s
(``SettingsController``, ``DiagnosticsController``); it never duplicates
that logic.

This module deliberately does NOT import PySide6 at module import time.
``_load_qt_classes()`` performs that import lazily (and caches the result),
so merely importing ``motedeck.qt_settings_app`` - e.g. transitively via
``settings_ui`` in a ``--dry-run`` smoke check, or from a pure test that
only needs ``remote_layout``/``shell_targets`` - never requires PySide6 to
be installed. ``run_settings_window()`` is the only real entry point, and
raises ``QtUnavailableError`` with an actionable message if PySide6-
Essentials is missing (source/dev runs only: the frozen build always bundles
the Qt runtime itself - see build/RemoteMicRC003.spec - so end users
never need to separately install Python or Qt).

``DiagnosticsController`` (XRBM-031's "检查与修复" fourth page) runs every
``windows_diagnostics.run_diagnostics()`` check on a plain background
``threading.Thread`` - never on the Qt GUI thread, so a slow WinRT/PortAudio
call can never freeze the window - and delivers the result back via a
cross-thread Qt signal (``Signal(object)``), which Qt automatically queues
onto the GUI thread because the receiving ``QObject`` was constructed there;
this is the standard, documented way to marshal a background-thread result
back to a Qt object living on a different thread, and needs no ``QThread``
subclass or extra locking. An ``_is_refreshing`` guard refuses to start a
second worker while one is already running (repeated "重新检测" clicks never
overlap).

Thread lifecycle at window close / process exit (XRBM-035, hardened again in
RETRY 1 - a real Windows CI crash, not merely a theoretical race,
superseded the previous "best-effort atexit join + daemon=True is good
enough" contract described here before): every background thread this
controller starts is tracked in ``_diagnostics_threads``, and
``_shutdown_diagnostics_workers()`` signals shutdown and makes a BOUNDED
join attempt on each (``_DIAGNOSTICS_THREAD_JOIN_TIMEOUT_SECONDS`` per
thread - DERIVED from ``windows_diagnostics.BLE_DISCOVERY_MAX_CANCELLATION_
SECONDS`` plus a safety margin, not an independently-guessed value - see
that constant's own definition below). The critical fix is WHEN this runs:
``run_settings_window()`` now calls it EXPLICITLY, synchronously, from a
``try/finally`` that starts right after ``DiagnosticsController`` is
constructed (i.e. right after its background worker could first exist) and
covers every exit path through ``app.exec()`` returning, ``engine.load()``
raising, or ``rootObjects()`` coming back empty - while every Qt/Python
object it built is still fully alive - not only via this module's
``atexit`` hook (``_shutdown_qt_settings_app_at_exit()``, still registered
as a defense-in-depth safety net for callers that bypass
``run_settings_window()``). A real Windows CI faulthandler dump proved the
old atexit-only timing insufficient: a background BLE-discovery worker was
still deep inside a native WinRT await when the interpreter itself began
finalizing, producing an ``0xC0000005`` access violation - daemon=True only
guarantees CPython does not block exit on a surviving thread, it says
nothing about whether that thread's native call can safely keep running
concurrently with interpreter teardown.

RETRY 1's independent review found the round-1 fix for the discovery side
itself - cancelling the asyncio Task awaiting ``discover_candidates()`` -
was ALSO insufficient: the locked pywinrt wrapper's own post-cancel wait is
itself unbounded (see ``windows_diagnostics.py``'s "-- BLE candidate --"
section for the exact source citation), so an in-process asyncio
cancellation request could never give a real hard bound either. BLE
candidate discovery therefore now runs in a genuinely separate, disposable
OS PROCESS (``windows_diagnostics._run_ble_diagnostics_subprocess()``) that
the parent can forcibly terminate/kill and CONFIRM dead within a real,
OS-enforced bound - the shutdown event doubles as that cancellation signal
(not just an emit-skip flag - see below), so a discovery attempt in flight
when shutdown begins is actually asked to stop and confirmed to have
stopped, giving the bounded join here a realistic chance to succeed instead
of only ever timing out. Every one of these threads is still created with
``daemon=True`` too, as a last-resort backstop if a future failure mode
ever defeats the process-level isolation above.

Shutdown-vs-teardown ordering (XRBM-031 RETRY 2, still true under XRBM-035):
a diagnostics worker still finishing around shutdown time must never emit
its result INTO a ``DiagnosticsController``/Qt runtime that
``_release_qt_classes_cache()`` may already have started tearing down. Two
things make this safe: ``_diagnostics_shutdown_event`` (a module-level
``threading.Event``) is set FIRST, before anything else, by
``_shutdown_diagnostics_workers()`` - ``refreshDiagnostics()`` refuses to
start a new worker once it is set, and a worker already running checks it
immediately before emitting and skips the emit entirely if it is set (any
exception the emit call raises anyway - the receiver could still be
mid-teardown despite the check - is caught and discarded, never crashing
the worker thread); and every worker's ``finally`` block unconditionally
calls ``_forget_diagnostics_thread()``, so the registry is cleaned up even
on that path. ``_shutdown_qt_settings_app_at_exit()`` still runs all three
shutdown steps (flag the shutdown, join outstanding workers, release the Qt
classes cache) in that explicit order, in one function - never relying on
Python's ``atexit`` LIFO-ordered execution of separately registered
functions (see that function's docstring for the full story).
"""

from __future__ import annotations

import atexit
from dataclasses import dataclass
import gc
import logging
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import (
    __version__,
    remote_selection,
    audio_playback,
    audio_output,
    bridge_control_windows,
    bridge_launcher,
    bridge_runtime_status,
    config,
    desktop_exit_diagnostics,
    device_catalog,
    element_navigation_control_windows,
    element_navigation_runtime,
    frida_compat,
    hid_elevation_windows,
    hotkey,
    hotkey_capture_windows,
    key_detection_bridge,
    key_mapping,
    local_microphone_windows,
    app_profiles,
    log_export,
    logging_setup,
    product_identity,
    dev_session,
    remote_layout,
    raw_input_windows,
    resources,
    taskbar_theme,
    running_apps_windows,
    settings_ui,
    quick_setup_windows,
    shell_targets,
    single_instance,
    startup_windows,
    tsf_input_windows,
    vb_cable_bundle,
    win32_keys,
    window_chrome_windows,
    windows_diagnostics,
)

# Use shipped documentation until the development repository has a public URL.
def _documentation_path(relative: str) -> str:
    if getattr(sys, "_MEIPASS", None):
        return str(Path(sys._MEIPASS) / "buttonpoint_docs" / relative)
    for parent in Path(__file__).resolve().parents:
        if (parent / "LICENSE.md").is_file() and (parent / "apps/windows/rc003/README.md").is_file():
            return str(parent / relative)
    return str(Path(__file__).resolve().parent / relative)


WEBSITE_URL = _documentation_path("README.md")
WEBSITE_GUIDE_URL = _documentation_path("apps/windows/rc003/README.md")
AUTHOR_URL = _documentation_path("apps/windows/rc003/ATTRIBUTION.md")
LICENSE_URL = _documentation_path("LICENSE.md")
VOKIE_WEBSITE_URL = "https://www.vokie.com"
# 快速配置里「没安装时点击访问官网下载安装软件」的三个输入法官网。
WETYPE_WEBSITE_URL = "https://z.weixin.qq.com/"
DOUBAO_WEBSITE_URL = "https://shurufa.doubao.com/pc"
CHATTERFLY_WEBSITE_URL = "https://chatterfly.tencent.com/"
# 语音页「语音键设置教程」入口，指向帮助站点的语音输入页。
VOICE_KEY_TUTORIAL_URL = WEBSITE_GUIDE_URL
# 设备页「软件协助」里的帮助入口，指向帮助站点首页。
HELP_CENTER_URL = WEBSITE_GUIDE_URL


# Only the physical microphone button can own RC003 audio. Other buttons use
# ordinary actions; only the microphone tap owns the mode-switch action.
_VOICE_MODE_CYCLE_LABEL = settings_ui._REFERENCE_ACTION_LABELS[
    key_mapping.ActionKind.VOICE_MODE_CYCLE
]
_ORDINARY_PRIMARY_ACTION_OPTIONS: List[str] = [
    option for option in dict.fromkeys(settings_ui._PRESET_KEY_COMBOS)
    if option != _VOICE_MODE_CYCLE_LABEL
]
_SECONDARY_ACTION_OPTIONS: List[str] = [
    settings_ui.SECONDARY_UNCONFIGURED_DISPLAY,
    *(option for option in _ORDINARY_PRIMARY_ACTION_OPTIONS
      if option not in {"禁用", settings_ui.CONTROL_DEVICE_LIST_LABEL}),
]


_COMBO_MODIFIER_LABELS = {
    "tv": "TV",
    "menu": "菜单",
    "home": "主页",
}

class QtUnavailableError(RuntimeError):
    """Raised by run_settings_window() when PySide6-Essentials is not
    importable. See module docstring.
    """


def _apply_application_icon(app, window, icon_type, icon_path: Path) -> None:
    """Applies one state icon to Qt's default and the loaded native window."""

    icon = icon_type(str(icon_path))
    set_application_icon = getattr(app, "setWindowIcon", None)
    if callable(set_application_icon):
        set_application_icon(icon)
    set_window_icon = getattr(window, "setIcon", None)
    if callable(set_window_icon):
        set_window_icon(icon)


def _apply_application_identity(app) -> None:
    """Applies the shared user-visible name to Qt's process identity."""

    from . import private_profile

    set_application_name = getattr(app, "setApplicationName", None)
    if callable(set_application_name):
        if private_profile.is_active():
            set_application_name(private_profile.CONFIG_APP_ID)
        else:
            set_application_name(product_identity.DISPLAY_NAME)
    set_display_name = getattr(app, "setApplicationDisplayName", None)
    if callable(set_display_name):
        set_display_name(product_identity.DISPLAY_NAME)
    set_organization_name = getattr(app, "setOrganizationName", None)
    if callable(set_organization_name) and private_profile.is_active():
        set_organization_name(private_profile.CONFIG_APP_ID)


_UI_LATIN_FAMILIES = (
    "Segoe UI Variable Text",
    "Segoe UI Variable Display",
    "Segoe UI",
    "Cascadia Mono",
    "Consolas",
)
_UI_CJK_FALLBACKS = ["Microsoft YaHei UI", "Microsoft YaHei"]


def _apply_ui_font_fallbacks(app) -> None:
    """Segoe UI has no CJK glyphs; without an explicit substitution Qt falls
    back to SimSun. Map every Latin UI family the QML uses to YaHei UI so
    Chinese text matches the design (font-family: Segoe UI, Microsoft YaHei UI).
    """

    try:
        from PySide6.QtGui import QFont
    except ImportError:
        return
    if sys.platform == "darwin":
        mac_cjk = ["PingFang SC", "Hiragino Sans GB"]
        for family in (".AppleSystemUIFont", "SF Pro Text", "SF Pro Display", "Helvetica Neue"):
            QFont.insertSubstitutions(family, mac_cjk)
        get_font = getattr(app, "font", None)
        set_font = getattr(app, "setFont", None)
        if not (callable(get_font) and callable(set_font)):
            return
        font = QFont(get_font())
        font.setFamilies(["PingFang SC", ".AppleSystemUIFont", "Hiragino Sans GB", "Helvetica Neue"])
        set_font(font)
        return
    for family in _UI_LATIN_FAMILIES:
        QFont.insertSubstitutions(family, _UI_CJK_FALLBACKS)
    get_font = getattr(app, "font", None)
    set_font = getattr(app, "setFont", None)
    if not (callable(get_font) and callable(set_font)):
        return
    font = QFont(get_font())
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI", *_UI_CJK_FALLBACKS])
    set_font(font)


def _connect_application_exit(app, controller) -> None:
    """Make full exit a host responsibility instead of relying only on QML."""

    controller.applicationExitReady.connect(app.quit)


def _qml_directory() -> Path:
    """Locates the ``qml/`` directory this module's QML files live in,
    mirroring resources.py's frozen-vs-source-checkout lookup: in a frozen
    (PyInstaller) build, ``build/RemoteMicRC003.spec`` collects the
    qml sources under ``motedeck_qml`` inside the COLLECT output, which the
    bootloader exposes via ``sys._MEIPASS`` at runtime (see resources.py's
    module docstring for why ``sys._MEIPASS`` - not the exe's own directory
    - is the correct base path for bundled, non-Python data in a one-dir
    build). In an unfrozen (source checkout or ``pip install``) run, the
    qml/ directory is simply this module's own sibling directory.
    """

    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root) / "motedeck_qml"
    return Path(__file__).resolve().parent / "qml"


def _settings_window_handle(window: object) -> int:
    if sys.platform != "win32":
        return 0
    try:
        hwnd = int(window.winId())  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return 0
    return hwnd if hwnd > 0 else 0


def _qml_popup_is_visible_modal(obj: object) -> bool:
    property_value = getattr(obj, "property", None)
    if not callable(property_value):
        return False
    try:
        modal = property_value("modal")
        visible = property_value("visible")
        opened = property_value("opened")
    except (AttributeError, RuntimeError, TypeError):
        return False
    from . import win32_input

    return win32_input.is_visible_modal_popup(
        modal=modal,
        visible=visible,
        opened=opened,
    )


def settings_window_has_visible_modal(
    window: object,
    *,
    _children: Optional[list] = None,
) -> bool:
    """True when a modal or unsaved dialog is open on the settings window."""

    if _children is None:
        find_children = getattr(window, "findChildren", None)
        if not callable(find_children):
            return False
        try:
            from PySide6.QtCore import QObject

            children = list(find_children(QObject))
        except Exception:
            return False
    else:
        children = list(_children)
    return any(_qml_popup_is_visible_modal(obj) for obj in children)


class _SettingsWindowModalGuard:
    """Inspect QML modal dialogs on the GUI thread from a worker thread."""

    def __init__(self, window: object) -> None:
        import threading

        from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
        from PySide6.QtGui import QGuiApplication

        self._window = window
        self._lock = threading.Lock()

        class _Helper(QObject):
            asked = Signal(object)

            def __init__(self) -> None:
                super().__init__()
                self.asked.connect(self._reply, Qt.QueuedConnection)

            @Slot(object)
            def _reply(self, payload: object) -> None:
                event, result = payload
                try:
                    result.append(settings_window_has_visible_modal(window))
                except Exception:
                    result.append(True)
                finally:
                    event.set()

        app = QGuiApplication.instance()
        helper = _Helper()
        if app is not None:
            helper.moveToThread(app.thread())
        self._helper = helper
        self._ui_thread = app.thread() if app is not None else None

    def check(self) -> bool:
        import threading

        from PySide6.QtCore import QThread

        if self._ui_thread is not None and QThread.currentThread() == self._ui_thread:
            return settings_window_has_visible_modal(self._window)
        with self._lock:
            event = threading.Event()
            result: list = []
            self._helper.asked.emit((event, result))
            if not event.wait(0.2):
                return True
            return bool(result[0]) if result else True


_settings_minimize_guard: Optional[_SettingsWindowModalGuard] = None


def _register_own_settings_minimize_target(window: object, hwnd: int) -> None:
    """Allow Home double-click to minimize this normal settings window."""

    global _settings_minimize_guard
    from . import win32_input

    if int(hwnd or 0) <= 0:
        _clear_own_settings_minimize_target()
        return
    _settings_minimize_guard = _SettingsWindowModalGuard(window)
    win32_input.register_own_main_settings_window(
        hwnd,
        modal_checker=_settings_minimize_guard.check,
    )


def _clear_own_settings_minimize_target() -> None:
    global _settings_minimize_guard
    from . import win32_input

    win32_input.register_own_main_settings_window(0)
    _settings_minimize_guard = None


def _mark_settings_window_for_activation(
    window: object,
    *,
    hwnd: Optional[int] = None,
) -> bool:
    """Mark the real native QML window for duplicate-launch reactivation."""

    resolved_hwnd = _settings_window_handle(window) if hwnd is None else int(hwnd)
    if not resolved_hwnd:
        return False
    return single_instance.mark_settings_window(resolved_hwnd)


_qt_classes_cache: Optional[dict] = None

# Every background diagnostics worker thread DiagnosticsController.
# refreshDiagnostics() starts is appended here (and discarded once it
# finishes - see _forget_diagnostics_thread()), purely so tests/diagnostics
# can observe how many are currently tracked. This is NOT what makes thread
# cleanup safe - see module docstring's "Thread lifecycle at process exit"
# section (XRBM-031 RETRY 1 item 6): _join_diagnostics_threads_at_exit()
# below only ever makes a bounded, best-effort join attempt; the actual
# safety property (process exit is never blocked indefinitely) comes from
# every one of these threads being created with daemon=True.
_diagnostics_threads: "list[threading.Thread]" = []
_diagnostics_threads_lock = threading.Lock()

# Settings and diagnostics workers can outlive bounded shutdown. Admission
# shares this gate; keep split-module globals until every target/finally retires.
_settings_worker_lock = threading.RLock()
_settings_worker_threads: set[threading.Thread] = set()
_settings_worker_admission_closed = False


def _register_settings_worker(thread: threading.Thread) -> None:
    with _settings_worker_lock:
        if _settings_worker_admission_closed:
            raise RuntimeError("Qt class cleanup has begun")
        _settings_worker_threads.add(thread)


def _forget_settings_worker(thread: threading.Thread) -> None:
    with _settings_worker_lock:
        _settings_worker_threads.discard(thread)


# Set exactly once, by _begin_diagnostics_shutdown() (only ever called from
# _shutdown_qt_settings_app_at_exit() in production - see that function's
# docstring), BEFORE anything else happens at process exit (XRBM-031 RETRY
# 2). refreshDiagnostics() refuses to start a new worker once this is set;
# a worker already running checks it immediately before emitting its result
# and skips the emit entirely if it is set, so a diagnostics result can
# never be delivered into a DiagnosticsController/Qt runtime that may
# already be mid-teardown. Tests that set this directly (rather than via
# _shutdown_qt_settings_app_at_exit()) MUST .clear() it afterward - it is
# process-global, persistent state, not per-test.
_diagnostics_shutdown_event = threading.Event()

# Cross-controller gate for the explicit active audio test. It prevents the
# connection page from saving a different endpoint or launching the bridge
# while the synthetic signal is in flight.
_vb_cable_test_active_event = threading.Event()

# Tracks the multi-step "detect and save CABLE Input" workflow across the
# DiagnosticsController and SettingsController. Full application exit waits
# for this event to clear so a late enumeration/preflight result cannot race
# Qt teardown or persist settings after exit has begun.
_driver_action_active_event = threading.Event()

# Safety margin on top of the longest diagnostics-child cancellation bound
# below. It covers the worker thread's own small amount of Python cleanup
# after the BLE or active-audio subprocess has been confirmed stopped.
_DIAGNOSTICS_THREAD_JOIN_SAFETY_MARGIN_SECONDS = 2.0

# Per-thread bound for the best-effort atexit join below - a module-level
# constant (rather than a literal inline) specifically so a test can lower
# it and prove the join is genuinely bounded/non-hanging without waiting
# out the real default (see tests/test_qt_settings_app.py).
#
# XRBM-035 RETRY 1 P1 #2: derive this from the subprocess layer's own
# cancellation constants, rather than an independent flat guess. The max()
# keeps both BLE discovery and the explicit VB-CABLE child inside the same
# bounded shutdown contract if either implementation changes later.
_VB_CABLE_BRIDGE_RECOVERY_SECONDS = (
    bridge_control_windows.DEFAULT_EXIT_TIMEOUT_SECONDS
    + bridge_launcher.DEFAULT_GRACE_CHECKS
    * bridge_launcher.DEFAULT_POLL_INTERVAL_SECONDS
)
_DIAGNOSTICS_THREAD_JOIN_TIMEOUT_SECONDS = (
    max(
        windows_diagnostics.BLE_DISCOVERY_MAX_CANCELLATION_SECONDS,
        windows_diagnostics.VB_CABLE_LOOPBACK_MAX_CANCELLATION_SECONDS
        + _VB_CABLE_BRIDGE_RECOVERY_SECONDS,
        windows_diagnostics.OUTPUT_ENDPOINT_PREFLIGHT_MAX_CANCELLATION_SECONDS,
    )
    + _DIAGNOSTICS_THREAD_JOIN_SAFETY_MARGIN_SECONDS
)

# A cancelled input start can spend up to five seconds waiting for its native
# hook/window to become ready, then another five seconds stopping the Raw
# Input listener and HID tap. Endpoint preflight has its own process-level
# cancellation bound. Derive the shared join ceiling from the longer path and
# leave a small margin for Python cleanup before Qt objects are released.
_INPUT_WORKER_MAX_START_SECONDS = 5.0
_INPUT_WORKER_MAX_STOP_SECONDS = 5.0
_SETTINGS_BACKGROUND_JOIN_SAFETY_MARGIN_SECONDS = 2.0
_SETTINGS_BACKGROUND_JOIN_TIMEOUT_SECONDS = (
    max(
        _INPUT_WORKER_MAX_START_SECONDS + _INPUT_WORKER_MAX_STOP_SECONDS,
        windows_diagnostics.OUTPUT_ENDPOINT_PREFLIGHT_MAX_CANCELLATION_SECONDS,
    )
    + _SETTINGS_BACKGROUND_JOIN_SAFETY_MARGIN_SECONDS
)
_APPLICATION_EXIT_WAIT_SAFETY_MARGIN_SECONDS = 2.0
_APPLICATION_EXIT_WAIT_TIMEOUT_SECONDS = (
    _SETTINGS_BACKGROUND_JOIN_TIMEOUT_SECONDS
    + bridge_control_windows.DEFAULT_EXIT_TIMEOUT_SECONDS
    + _APPLICATION_EXIT_WAIT_SAFETY_MARGIN_SECONDS
)

_APPLICATION_EXIT_SAVE_WAIT_TIMEOUT_SECONDS = (
    windows_diagnostics.OUTPUT_ENDPOINT_PREFLIGHT_PROCESS_TIMEOUT_SECONDS
    + windows_diagnostics.OUTPUT_ENDPOINT_PREFLIGHT_MAX_CANCELLATION_SECONDS
    + _SETTINGS_BACKGROUND_JOIN_SAFETY_MARGIN_SECONDS
)
_APPLICATION_EXIT_POLL_INTERVAL_MS = 100
_BRIDGE_STATUS_STALE_AFTER_SECONDS = 20.0
_BRIDGE_STATUS_MISSING_AFTER_SECONDS = _BRIDGE_STATUS_STALE_AFTER_SECONDS
_BRIDGE_RECONNECT_BUSY_TIMEOUT_MS = 10_000

# 快速配置里「创建微信输入法语音键」用的语音键名字，也是幂等判断的依据。
WETYPE_VOICE_KEY_NAME = config.WETYPE_VOICE_KEY_NAME
# 豆包输入法同理；它走驱动级注入，建键时会一并把麦克风键切成已装的驱动。
DOUBAO_VOICE_KEY_NAME = "豆包输入法语音"
# Chatterfly 的三个语音功能各建一个语音键，名字是应用名 + 界面上的功能名。
CHATTERFLY_VOICE_KEY_NAMES = (
    "Chatterfly语音输入",
    "Chatterfly指令模式",
    "Chatterfly翻译",
)


@dataclass(frozen=True)
class _VbCableTestWorkflowResult:
    loopback_result: object = None
    bridge_was_running: bool = False
    stop_error: str = ""
    restart_result: object = None
    restart_skipped_for_exit: bool = False


@dataclass(frozen=True)
class _InputStartResult:
    kind: str
    ok: bool
    message: str = ""
    hotkey_capture: object = None
    bridge_request: object = None
    listener: object = None
    tap: object = None
    failures: tuple[str, ...] = ()


@dataclass(frozen=True)
class _InputStopResult:
    kind: str
    ok: bool
    message: str = ""
    hotkey_capture: object = None
    bridge_request: object = None
    listener: object = None
    tap: object = None


class _AnyEvent:
    """Read-only event view that is set when any source event is set."""

    def __init__(self, *events: threading.Event) -> None:
        self._events = events

    def is_set(self) -> bool:
        return any(event.is_set() for event in self._events)


def _remember_diagnostics_thread(thread: "threading.Thread") -> None:
    with _settings_worker_lock:
        if _settings_worker_admission_closed or _diagnostics_shutdown_event.is_set():
            raise RuntimeError("Qt diagnostics cleanup has begun")
        with _diagnostics_threads_lock:
            _diagnostics_threads.append(thread)


def _forget_diagnostics_thread(thread: "threading.Thread") -> None:
    with _diagnostics_threads_lock:
        if thread in _diagnostics_threads:
            _diagnostics_threads.remove(thread)


def _begin_diagnostics_shutdown() -> None:
    """Flags that process shutdown has begun - see
    ``_diagnostics_shutdown_event``'s own comment above and
    ``_shutdown_qt_settings_app_at_exit()``'s docstring below for the full
    ordering contract this is one step of. Idempotent (``Event.set()`` is
    always safe to call more than once); kept as its own tiny function
    purely so a test can call/assert on this ONE step in isolation from the
    join/cache-release steps that follow it.
    """

    _diagnostics_shutdown_event.set()


def _join_diagnostics_threads_at_exit() -> None:
    """Best-effort courtesy only - see module docstring's "Thread lifecycle
    at process exit" section. Never treat this function returning as proof
    every thread it attempted to join has actually stopped. Deliberately
    does NOT itself touch ``_diagnostics_shutdown_event`` (that is
    ``_begin_diagnostics_shutdown()``'s job, called separately, first, by
    ``_shutdown_qt_settings_app_at_exit()``) - kept orthogonal so tests can
    still call this function alone (as XRBM-031 RETRY 1's tests already do)
    without it leaving global shutdown state behind for later tests.
    """

    with _diagnostics_threads_lock:
        threads = list(_diagnostics_threads)
    for thread in threads:
        try:
            thread.join(timeout=_DIAGNOSTICS_THREAD_JOIN_TIMEOUT_SECONDS)
        except RuntimeError:
            # Admission intentionally precedes Thread.start(). A paused starter
            # still owns the cache; it is not a completed worker or a lost lease.
            if getattr(thread, "ident", object()) is not None:
                raise


def _release_qt_classes_cache() -> bool:
    """Drops this module's cached dynamically-created
    ``QObject``/``QAbstractListModel`` subclasses and asks the cyclic
    garbage collector to reclaim them while the interpreter is still fully
    alive, rather than leaving that to CPython's own shutdown-time
    finalization pass. Only ever called from
    ``_shutdown_qt_settings_app_at_exit()`` below (see that function's
    docstring for why it must run LAST, after diagnostics shutdown/join).

    Root cause this works around: ``PySide6.QtCore.Property`` descriptors
    hold a reference cycle back to their owning class that shiboken's C
    extension type does not fully support ``tp_clear`` for - reproduced
    with a minimal, completely unrelated repro (a single trivial
    ``Property``-having ``QObject`` subclass, left referenced at module
    scope with no closures, no caching, nothing else from this project
    involved). ``gc.collect()`` called explicitly *before* shutdown resolves
    that same cycle cleanly; the identical cycle left for ``Py_FinalizeEx``'s
    own final collection pass instead prints
    ``ResourceWarning: gc: N uncollectable objects at shutdown`` - a
    substring this project's ``windows-motedeck-ci.yml`` test-suite step
    explicitly greps for and fails the build on (see
    tests/test_qt_lifecycle_cleanup.py for the subprocess-based regression
    proving this exact command stays clean).

    The mouse controller can be imported before ``_load_qt_classes()``.
    Release that module even when the settings classes were never cached.
    """

    global _qt_classes_cache, _settings_worker_admission_closed
    with _settings_worker_lock:
        # Count admission before Thread.start(), not only is_alive(): otherwise
        # a newly admitted target can race the module-dictionary clearing.
        with _diagnostics_threads_lock:
            diagnostics_count = len(_diagnostics_threads)
        if _settings_worker_threads or diagnostics_count:
            logging.getLogger(__name__).warning(
                "Qt class cleanup_pending: settings=%d diagnostics=%d worker(s) still owned",
                len(_settings_worker_threads), diagnostics_count,
            )
            return False
        _settings_worker_admission_closed = True
    mouse_control_module = __package__ + ".mouse_control_qt"
    if _qt_classes_cache is None and mouse_control_module not in sys.modules:
        return True
    _qt_classes_cache = None
    _package = sys.modules.get(__package__)
    for _qml_module_name in (__package__ + ".qt_settings_mapping_model",
                             __package__ + ".qt_settings_controller",
                             __package__ + ".qt_settings_diagnostics_panel",
                             mouse_control_module):
        _qml_module = sys.modules.pop(_qml_module_name, None)
        # The import machinery binds every submodule as an attribute of its
        # parent package (``from .qt_settings_controller import ...`` sets
        # ``motedeck.qt_settings_controller``), so popping ``sys.modules``
        # alone leaves the whole cluster reachable through the package dict.
        # Both bindings must go - and the module namespace must be emptied
        # BEFORE ``gc.collect()``: once the modules are dropped, the
        # module -> class -> ``Property`` -> fget -> module-dict cycle sits
        # entirely inside unreachable objects whose shiboken ``Property``
        # and ``Shiboken.ObjectType`` slots cannot be cleared, so the
        # collector can detect but never break it and reports it as
        # ``ResourceWarning: gc: N uncollectable objects at shutdown`` - the
        # exact substring this function exists to prevent (verified with a
        # minimal repro: a module-scope ``QObject`` + ``Property`` class
        # leaves 1 uncollectable when its module is merely dropped, and 0
        # when the module ``__dict__`` is cleared first). Emptying the
        # namespace removes the module-dict -> class edge, collapsing the
        # rest of the cluster by plain refcounting that the collector CAN
        # finish. (Pre-split there was no such edge to worry about: the
        # classes lived inside ``_load_qt_classes()`` and their ``__globals__``
        # pointed at THIS still-alive module, whose dict CPython empties
        # itself during finalization.) A later ``_load_qt_classes()`` call
        # simply re-imports the modules fresh - nothing here is cached
        # across a release.
        if _package is not None:
            _package.__dict__.pop(_qml_module_name.rpartition(".")[2], None)
        if _qml_module is not None:
            # Legacy package imports are aliases of this exact object. Remove
            # every registered alias before clearing it so a later old-name
            # import cannot retrieve an empty, already released Qt module.
            for _alias, _aliased_module in list(sys.modules.items()):
                if _aliased_module is _qml_module:
                    sys.modules.pop(_alias, None)
                    _parent_name, _, _attribute = _alias.rpartition(".")
                    _parent = sys.modules.get(_parent_name)
                    if _parent is not None:
                        _parent.__dict__.pop(_attribute, None)
            _qml_module.__dict__.clear()
    gc.collect()
    return True


def _shutdown_diagnostics_workers() -> None:
    """The ONE production shutdown contract for in-flight diagnostics
    workers (XRBM-035): flag shutdown, THEN bounded-wait for every tracked
    worker thread - steps 1+2 of ``_shutdown_qt_settings_app_at_exit()``'s
    three steps, factored out into their own function so both
    ``run_settings_window()`` (called explicitly right after ``app.exec()``
    returns, while every Qt/Python object it built is still fully alive -
    see that function) and the real QML load probe
    (``tests/test_qt_settings_app.py``'s ``_QML_LOAD_PROBE_SCRIPT``, which
    reproduces a settings window closing before a real background BLE
    discovery finishes) call the EXACT SAME helper, instead of each
    reimplementing shutdown or relying solely on this module's ``atexit``
    hook.

    Why this matters (XRBM-034 REPLAN, XRBM-035 red evidence): a Windows CI
    run's faulthandler dump showed the real crash thread still deep inside
    ``ble_transport_winrt.discover_candidates()``'s WinRT
    ``find_all_async_aqs_filter`` await, called from a
    ``DiagnosticsController`` background worker, well after this module's
    own ``atexit``-only join had already returned (its 2-second best-effort
    bound elapsing without the thread actually stopping) - by the time the
    interpreter itself began finalizing, that native WinRT call was still
    running concurrently with CPython/shiboken teardown, producing the
    observed ``0xC0000005`` access violation. Calling this function
    EXPLICITLY, synchronously, at the natural point the window is closing
    (not only via ``atexit``, which can fire arbitrarily late relative to
    Qt/native object teardown) gives every in-flight BLE discovery a real,
    bounded chance to be forcibly terminated and CONFIRMED dead at the OS
    process level (see
    ``windows_diagnostics._run_ble_diagnostics_subprocess()``) before that
    teardown ever begins - not merely a best-effort join on a thread nothing
    ever asked to stop.

    Idempotent - ``_begin_diagnostics_shutdown()`` is (``Event.set()`` is
    always safe to call more than once) and ``_join_diagnostics_threads_at_
    exit()`` is (an empty/already-finished registry joins instantly) - safe
    to call once here and again later via ``_shutdown_qt_settings_app_at_
    exit()`` as a defense-in-depth safety net for any path that does not go
    through ``run_settings_window()``.
    """

    _begin_diagnostics_shutdown()
    _join_diagnostics_threads_at_exit()


def _shutdown_qt_settings_app_at_exit() -> None:
    """The ONLY function this module registers via ``atexit`` (XRBM-031
    RETRY 2). Runs every shutdown step in one explicit, hard-coded order:

    1.-2. ``_shutdown_diagnostics_workers()`` - flags shutdown, then makes a
       bounded join attempt on every tracked worker thread (see that
       function's own docstring for why this is also called explicitly by
       ``run_settings_window()``, not only reached here);
    3. ``_release_qt_classes_cache()`` - only now, after every worker has
       finished, release the cached Qt classes. Any admitted settings or
       diagnostics worker retains the cache and reports cleanup_pending;
       timeout is not exit.

    Why this is ONE function instead of separately ``atexit.register()``-ing
    each step (which is what the original XRBM-031 submission and its RETRY
    1 fix both did): ``atexit`` runs its registered functions in LIFO order
    (last registered, first executed) - registering the join hook first and
    the cache-release hook second, as before, meant the cache release
    actually ran FIRST at real process exit, the reverse of the order this
    module's own docstring already claimed. A diagnostics worker finishing
    right around that window could then emit its result into a
    ``DiagnosticsController``/Qt runtime whose cached classes were already
    being torn down. Collapsing every step into one function and
    registering that ONE function removes the dependency on ``atexit``'s
    LIFO ordering (and the silent-breakage risk of some future edit
    reordering two separate ``atexit.register()`` calls) entirely - the
    order is just ordinary, explicit Python statement order here.

    This remains registered as a defense-in-depth safety net (e.g. for a
    caller that never reaches ``run_settings_window()``'s own explicit
    call) - production windows must never depend on ``atexit`` alone; see
    ``_shutdown_diagnostics_workers()``'s docstring for why.
    """

    _shutdown_diagnostics_workers()
    _release_qt_classes_cache()


atexit.register(_shutdown_qt_settings_app_at_exit)


def _load_qt_classes() -> dict:
    """Lazily load the upstream-shaped Qt modules; keep one cache per process.

    Private controller behavior is mechanically preserved. Cross-module runtime
    state and test seams remain owned by this entry module through explicit
    ``_app`` references, rather than stale copies of mutable configuration.
    """
    global _qt_classes_cache, app_icons, vokie_bridge, _settings_worker_admission_closed
    if _qt_classes_cache is not None:
        return _qt_classes_cache
    try:
        from .qt_settings_qml_tokens import (
            QApplication, QIcon, QQmlApplicationEngine, QQuickStyle,
            QUrl, Qt, qmlRegisterSingletonInstance,
        )
    except ImportError as exc:
        raise QtUnavailableError(
            "PySide6-Essentials 未安装，无法打开 Qt 设置界面。源码运行请先在本项目"
            "的虚拟环境中执行 `pip install -r requirements.txt`（已包含 "
            f"PySide6-Essentials）；打包后的 {product_identity.windows_executable_name(__version__)} 自带 Qt 运行"
            "时，不需要终端用户单独安装 Python 或 Qt。"
        ) from exc
    from . import app_icons, vokie_bridge
    from .qt_settings_mapping_model import ButtonMappingModel
    from .qt_settings_controller import SettingsController
    from .qt_settings_diagnostics_panel import DiagnosticsController
    _qt_classes_cache = {
        # Keep the established cache key for tests/callers, but construct the
        # QWidget-capable application required by embedded element navigation.
        "QGuiApplication": QApplication,
        "QIcon": QIcon,
        "QQmlApplicationEngine": QQmlApplicationEngine,
        "QQuickStyle": QQuickStyle,
        "QUrl": QUrl,
        "Qt": Qt,
        "qmlRegisterSingletonInstance": qmlRegisterSingletonInstance,
        "ButtonMappingModel": ButtonMappingModel,
        "SettingsController": SettingsController,
        "DiagnosticsController": DiagnosticsController,
    }
    with _settings_worker_lock:
        _settings_worker_admission_closed = False
    return _qt_classes_cache


# QML module/type names for the two QML singletons below - never
# "controller"/"model" (see run_settings_window()'s registration call for
# why).
_QML_MODULE_URI = "OvbRc003Settings"
_QML_CONTROLLER_TYPE_NAME = "SettingsController"
_QML_MAPPING_MODEL_TYPE_NAME = "ButtonMappingModel"
_QML_DIAGNOSTICS_TYPE_NAME = "DiagnosticsController"  # XRBM-031
_QML_MOUSE_TYPE_NAME = "MouseControlController"

_renderer_preference_applied = False


def _prefer_opengl_renderer() -> None:
    """Windows 的 D3D11 flip-model 交换链在拉伸窗口时会先露出纯黑的新区域
    （GDI 擦除/窗口类背景画刷都无效），OpenGL 后端不会。只在确实能创建
    OpenGL 3.2 上下文时才切换，避免在没有桌面 OpenGL 的机器（远程桌面、
    部分虚拟机）上得到一扇黑窗。必须在第一个 QQuickWindow 之前调用。
    """

    global _renderer_preference_applied
    if _renderer_preference_applied or sys.platform != "win32":
        return
    _renderer_preference_applied = True
    try:
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat
        from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
    except ImportError:
        return
    try:
        surface_format = QSurfaceFormat()
        surface_format.setVersion(3, 2)
        surface_format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        context = QOpenGLContext()
        context.setFormat(surface_format)
        if not context.create():
            return
        surface = QOffscreenSurface()
        surface.setFormat(context.format())
        surface.create()
        if not surface.isValid() or not context.makeCurrent(surface):
            return
        context.doneCurrent()
        QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.OpenGL)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return


def _install_mapping_editor_hover_relay(window) -> None:
    """按键页编辑面板打开期间，把窗口鼠标位置转发给 QML 的旁路。

    编辑面板是非模态 Popup，但它一打开，QQuickOverlay 的事件过滤器就会把
    HoverMove/MouseMove 重定向给 Popup 后吞掉，面板外页面区域的任何 item
    （照片热区的 HoverHandler、挂在 Overlay 上的 MouseArea 都试过）都收
    不到悬浮事件——QML 层无解。这个窗口级事件过滤器装在窗口对象上，先于
    Overlay 的过滤器拿到原始事件：面板打开期间把鼠标位置写进按键页根
    item 的 editorHoverScenePos 属性，页面自己用热区矩形算命中并点亮键形
    高亮。

    按键页根 item 由 objectName（"buttonsPageRoot"）定位并缓存；页面
    Loader 卸载后 C++ 对象失效时，属性读取会抛 RuntimeError，此时清缓存
    并放弃转发。这里的异常全部吞掉——它只是一个锦上添花的悬浮预览，绝
    不能让主窗口的任何事件处理因此报错。
    """

    from PySide6.QtCore import QEvent, QObject, QPointF

    class _Relay(QObject):
        def __init__(self, win):
            super().__init__(win)
            self._window = win
            self._page = None

        def _find_page(self):
            try:
                content = self._window.contentItem()
            except RuntimeError:
                return None
            if content is None:
                return None
            stack = list(content.childItems())
            while stack:
                item = stack.pop()
                try:
                    if item.objectName() == "buttonsPageRoot":
                        return item
                    stack.extend(item.childItems())
                except RuntimeError:
                    stack = []
            return None

        def _drop_page(self):
            self._page = None

        def eventFilter(self, watched, event):
            try:
                etype = event.type()
                if etype not in (
                    QEvent.Type.MouseMove,
                    QEvent.Type.HoverEnter,
                    QEvent.Type.HoverMove,
                    QEvent.Type.HoverLeave,
                ):
                    return False
                page = self._page
                if page is None:
                    page = self._find_page()
                    if page is None:
                        return False
                    self._page = page
                if not page.property("mappingPanelOpen"):
                    return False
                if etype == QEvent.Type.HoverLeave:
                    page.setProperty("editorHoverScenePos", QPointF(-1.0, -1.0))
                    return False
                pos = event.position()
                page.setProperty("editorHoverScenePos", QPointF(pos.x(), pos.y()))
            except RuntimeError:
                self._drop_page()
            return False

    relay = _Relay(window)
    window.installEventFilter(relay)
    # 返回值必须被调用方保活：没有 Python 引用时 PySide 可能回收包装对象，
    # 事件过滤器的 Python 覆写会随之失效。
    return relay


def _gate_owned_diagnostics() -> None:
    from . import owned_diagnostic_process
    owned_diagnostic_process.begin_shutdown()


def _shutdown_owned_diagnostics() -> None:
    from . import owned_diagnostic_process
    owned_diagnostic_process.shutdown_diagnostics()


def _shutdown_winuhid_host() -> bool:
    """Final-process-only close, after bridge input cleanup had its turn."""
    try:
        from . import winuhid_host_windows
        winuhid_host_windows.shutdown_host()
        complete = True
    except Exception:
        complete = False
    if not complete:
        logging_setup.get_logger(config.config_root()).error(
            "WinUHid host cleanup pending; owner retained, shutdown not confirmed"
        )
    return complete


def _shutdown_mouse_controller(controller, *, timeout: float = 0.2) -> bool:
    """Final cleanup also covers QML load failure, before aboutToQuit exists."""
    if controller is None:
        return True
    try:
        complete = controller.shutdown(timeout=timeout) is True
    except Exception:
        complete = False
    if not complete:
        logging_setup.get_logger(config.config_root()).error(
            "Mousemaster cleanup pending; owner retained, shutdown not confirmed"
        )
    return complete


def _watch_skin_input(app, skin_controller):
    from PySide6.QtCore import QEvent, QObject, QTimer, Qt

    class SkinInputFilter(QObject):
        def __init__(self):
            super().__init__(skin_controller)
            self.mouse_buttons = Qt.MouseButton.NoButton
            self.touch_devices = set()
            self.tablet_devices = set()
            self.pressed_keys = set()
            self.release_timer = QTimer(self)
            self.release_timer.setSingleShot(True)
            self.release_timer.timeout.connect(self.publish)

        def publish(self):
            skin_controller.set_input_active(bool(
                self.mouse_buttons or self.touch_devices or self.tablet_devices or self.pressed_keys
            ))

        def eventFilter(self, receiver, event):
            event_type = event.type()
            if event_type in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                self.mouse_buttons = event.buttons()
                self.release_timer.stop()
                self.publish()
            elif event_type in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease):
                self.mouse_buttons = event.buttons()
                self.release_timer.start(0)  # after controls process the release
            elif event_type == QEvent.Type.TabletPress:
                self.tablet_devices.add(event.device().systemId())
                self.release_timer.stop()
                self.publish()
            elif event_type == QEvent.Type.TabletRelease:
                self.tablet_devices.discard(event.device().systemId())
                self.release_timer.start(0)
            elif event_type == QEvent.Type.TouchBegin:
                self.touch_devices.add(event.device().systemId())
                self.release_timer.stop()
                self.publish()
            elif event_type in (QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
                self.touch_devices.discard(event.device().systemId())
                self.release_timer.start(0)
            elif event_type == QEvent.Type.KeyPress and not event.isAutoRepeat():
                self.pressed_keys.add(event.key())
                self.release_timer.stop()
                self.publish()
            elif event_type == QEvent.Type.KeyRelease and not event.isAutoRepeat():
                self.pressed_keys.discard(event.key())
                self.release_timer.start(0)
            elif event_type == QEvent.Type.ApplicationDeactivate:
                self.mouse_buttons = Qt.MouseButton.NoButton
                self.touch_devices.clear()
                self.tablet_devices.clear()
                self.pressed_keys.clear()
                self.release_timer.start(0)
            return False

    event_filter = SkinInputFilter()
    # PySide must retain the exact Python wrapper that implements eventFilter.
    skin_controller._input_event_filter = event_filter
    app.installEventFilter(event_filter)


def _attach_phone_desktop(app, root_window, controller, skin_controller=None):
    """Optional Windows-only mobile owner; never keys off the RC003 receiver."""
    if sys.platform != "win32" or not controller.automatic_services_allowed():
        return None
    signal = getattr(root_window, "openPhoneControllerRequested", None)
    if signal is None:
        return None
    try:
        from PySide6.QtCore import QTimer
        from .mobile_controller.windows.host_qt import PhoneDesktop

        appearance = root_window if skin_controller is not None else None
        owner = PhoneDesktop(config.config_root(), skin_controller=skin_controller, appearance=appearance)
        signal.connect(owner.open)
        # Retain this exact process owner while any native shutdown is pending.
        app._buttonpoint_phone_desktop = owner
        root_window.setProperty("phoneControllerAvailable", True)
        QTimer.singleShot(0, owner.start_configured)
        return owner
    except Exception as exc:
        try:
            logging_setup.get_logger(config.config_root()).warning(
                "phone controller unavailable: %s", type(exc).__name__
            )
        except Exception:
            pass
        return None


def run_settings_window(
    *, start_hidden: bool = False, start_bridge: bool = False, install_control=None
) -> int:
    """Builds and runs the Qt Quick/QML settings window. Blocks until the
    window is closed (``QGuiApplication.exec()``), then returns its exit
    code. Raises ``QtUnavailableError`` (via ``_load_qt_classes()``) if
    PySide6-Essentials is not installed, or if ``main.qml`` fails to load at
    all (e.g. a corrupted/incomplete frozen build missing its bundled qml/
    directory) - never silently opens a blank/broken window.
    """

    classes = _load_qt_classes()
    QGuiApplication = classes["QGuiApplication"]
    QIcon = classes["QIcon"]
    QQmlApplicationEngine = classes["QQmlApplicationEngine"]
    QQuickStyle = classes["QQuickStyle"]
    QUrl = classes["QUrl"]
    qmlRegisterSingletonInstance = classes["qmlRegisterSingletonInstance"]
    ButtonMappingModel = classes["ButtonMappingModel"]
    SettingsController = classes["SettingsController"]
    DiagnosticsController = classes["DiagnosticsController"]

    # Windows 11 Fluent look (In-scope item 7/DESIGN_VARIANCE): QQuickStyle
    # must be set before the QGuiApplication/engine is constructed. Qt 6.7+
    # ships "FluentWinUI3" specifically to emulate the Windows 11 Fluent
    # design language for Qt Quick Controls; it renders (as a software
    # fallback, not native WinUI3) on non-Windows hosts too, which is what
    # this candidate's offscreen render/screenshot step below relies on.
    QQuickStyle.setStyle("FluentWinUI3")

    try:
        from . import taskbar_identity_windows
        taskbar_identity_windows.set_process_app_user_model_id()
    except Exception:
        pass

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    lifecycle_heartbeat = desktop_exit_diagnostics.heartbeat_callback()
    if lifecycle_heartbeat is not None:
        app.commitDataRequest.connect(
            lambda _manager: desktop_exit_diagnostics.record(
                "windows_session_end_requested", exit_source="windows_session_end_requested",
            )
        )
        app.aboutToQuit.connect(lambda: desktop_exit_diagnostics.record("qt_about_to_quit"))
    _apply_application_identity(app)
    _apply_ui_font_fallbacks(app)
    _prefer_opengl_renderer()
    set_quit_on_last_window_closed = getattr(
        app, "setQuitOnLastWindowClosed", None
    )
    if callable(set_quit_on_last_window_closed):
        set_quit_on_last_window_closed(False)

    model = ButtonMappingModel()
    controller = SettingsController(
        model,
        start_hidden=start_hidden,
        start_bridge=start_bridge,
    )
    # After construction, not in __init__: tests build controllers against
    # temp configs and must not read the real WeType shared-data file.
    if not dev_session.is_isolated():
        controller.applyWeTypeVoiceHotkeyIfAuto()
    _connect_application_exit(app, controller)

    root_window = None
    phone_desktop = None
    mouse_controller = None
    ui_translator = None
    skin_controller = None
    skin_badge = None
    lifecycle_timer = None

    def update_application_icon() -> None:
        # Title bar and taskbar use ButtonPoint artwork in the taskbar theme.
        path = resources.find_window_icon()
        if path is not None:
            _apply_application_icon(app, root_window, QIcon, path)

    controller.taskbarChromeChanged.connect(update_application_icon)
    update_application_icon()
    diagnostics_controller = DiagnosticsController(
        controller,
        config.config_root(),
        auto_refresh=False,
    )

    # SettingsController has already started its endpoint/program status
    # workers here. Diagnostics are intentionally deferred until QML reports
    # its first frame, but may also exist before app.exec() returns. Every exit
    # path from this point therefore shares the same cleanup chain, including
    # engine.load() failures and an empty rootObjects() result.
    try:
        # Exposed to QML as SINGLETONS (resolved through the type/import
        # system at document-compile time), not as engine.rootContext()
        # context properties: a root-context property is resolved
        # dynamically through each QML object's context chain, and -
        # empirically, reproduced with a minimal isolated repro during this
        # task - a context property can observe a transient/incorrectly-null
        # value the first time it is read from a binding evaluated during a
        # child component's own construction (e.g. a ListView's
        # currentIndex binding, or any property evaluated inside a
        # ScrollView's deferred content), before every containing component
        # has finished having its own externally-supplied properties
        # assigned. A qmlRegisterSingletonInstance()-registered type has no
        # such hazard: every file that `import`s this module gets the exact
        # same already-fully-constructed instance immediately, with no
        # per-context propagation/ordering involved at all.
        qmlRegisterSingletonInstance(
            SettingsController,
            _QML_MODULE_URI,
            1,
            0,
            _QML_CONTROLLER_TYPE_NAME,
            controller,
        )
        qmlRegisterSingletonInstance(
            ButtonMappingModel,
            _QML_MODULE_URI,
            1,
            0,
            _QML_MAPPING_MODEL_TYPE_NAME,
            model,
        )
        qmlRegisterSingletonInstance(
            DiagnosticsController,
            _QML_MODULE_URI,
            1,
            0,
            _QML_DIAGNOSTICS_TYPE_NAME,
            diagnostics_controller,
        )
        from .mouse_control_qt import MouseControlController

        mouse_controller = MouseControlController(
            follow_bridge=controller.automatic_services_allowed()
        )

        def update_mouse_routing() -> None:
            controller.set_mouse_routing_active(mouse_controller.routingActive)

        mouse_controller.changed.connect(update_mouse_routing)
        update_mouse_routing()
        qmlRegisterSingletonInstance(
            MouseControlController,
            _QML_MODULE_URI,
            1,
            0,
            _QML_MOUSE_TYPE_NAME,
            mouse_controller,
        )
        about_to_quit = getattr(app, "aboutToQuit", None)
        if about_to_quit is not None:
            about_to_quit.connect(mouse_controller.shutdown)

        engine = QQmlApplicationEngine()
        if dev_session.is_isolated():
            engine.rootContext().setContextProperty(
                "isolatedAppearanceSettingsUrl", QUrl.fromLocalFile(str(config.config_root() / "ui.ini")),
            )
        if sys.platform == "win32" and callable(getattr(engine, "rootContext", None)):
            from .skin.native_assets import native_skin_root
            from .skin.qt_adapter import SkinController, asuka_resource, eva08_resource

            skin_controller = SkinController(
                native_skin_root(config.config_root()), parent=engine, eva08_archive=eva08_resource(),
                asuka_archive=asuka_resource(),
            )
            engine.rootContext().setContextProperty("skin", skin_controller)
            _watch_skin_input(app, skin_controller)
        qml_dir = _qml_directory()
        engine.addImportPath(str(qml_dir))
        if callable(getattr(app, "installTranslator", None)) and callable(getattr(engine, "uiLanguage", None)):
            from .ui_translation import install_ui_translator

            ui_translator = install_ui_translator(app, engine, qml_dir)

        main_qml = qml_dir / "main.qml"
        engine.load(QUrl.fromLocalFile(str(main_qml)))
        root_objects = engine.rootObjects()
        if not root_objects:
            raise QtUnavailableError(f"无法加载 QML 设置界面：{main_qml} 未能成功加载。")
        root_window = root_objects[0]
        update_application_icon()
        window_chrome_windows.apply_settings_window_chrome(root_window)
        window_chrome_windows.install_frameless_window(root_window)
        # 过滤器返回值必须保活到窗口关闭（见函数 docstring）：没有 Python
        # 引用时 PySide 可能回收包装对象，Python 覆写的 eventFilter 随之失效。
        mapping_editor_hover_relay = _install_mapping_editor_hover_relay(
            root_window
        )

        if skin_controller is not None and getattr(app, "platformName", lambda: "")() == "windows":
            from .skin.taskbar_art import TaskbarSkinBadge
            skin_badge = TaskbarSkinBadge(app, root_window, lambda: controller.taskbarIconHidden)

        def skin_image_path(slot):
            if skin_controller is None:
                return None
            return skin_controller.appearance_image_path(slot, bool(root_window.property("darkMode")))

        def update_native_window_icon() -> None:
            path = resources.find_window_icon()
            icon_path = str(path) if path is not None else None
            if icon_path is not None:
                window_chrome_windows.apply_native_window_icon(
                    root_window,
                    icon_path,
                )
            # Scope the change to this HWND and its private taskbar identity.
            # The inherited MoteDeck installer and its shortcuts are shared
            # with the official app; do not rewrite them or reset Explorer's
            # global icon cache.
            try:
                from . import taskbar_identity_windows
                taskbar_identity_windows.apply_taskbar_app_identity(
                    root_window,
                    icon_path=icon_path,
                    show_in_taskbar=not controller.taskbarIconHidden,
                )
            except Exception:
                pass

        update_native_window_icon()
        controller.taskbarChromeChanged.connect(update_native_window_icon)
        if skin_controller is not None:
            last_icons = (None, None)

            def update_skin_window_icon(*_args, force=False):
                nonlocal last_icons
                app_art = skin_image_path("app/icon")
                taskbar_art = skin_image_path("app/taskbar") or app_art
                icons = app_art, taskbar_art
                if force or icons != last_icons:
                    if taskbar_art is not None:
                        default_icon = resources.find_window_icon()
                        app.setWindowIcon(QIcon(str(app_art or default_icon or taskbar_art)))
                        root_window.setIcon(QIcon(str(taskbar_art)))
                    elif last_icons[1] is not None:
                        update_application_icon()
                        update_native_window_icon()
                    last_icons = icons
                if skin_badge is not None:
                    skin_badge.set_artwork(skin_image_path("app/badge"))

            update_skin_window_icon()
            skin_controller.changed.connect(update_skin_window_icon)
            root_window.darkModeChanged.connect(update_skin_window_icon)
            controller.taskbarChromeChanged.connect(lambda: update_skin_window_icon(force=True))

        # The real QML window and full-exit signal are ready here. Publish the
        # capability before optional element navigation startup, whose bounded
        # native hook waits must not make another version misclassify this copy.
        settings_window_hwnd = _settings_window_handle(root_window)
        controller._settings_window_hwnd = settings_window_hwnd
        if not dev_session.is_isolated():
            single_instance.register_settings_window_restore_event(settings_window_hwnd)
            _mark_settings_window_for_activation(root_window, hwnd=settings_window_hwnd)
            _register_own_settings_minimize_target(root_window, settings_window_hwnd)
        from . import taskbar_identity_windows

        def update_taskbar_visibility(*_args) -> None:
            if sys.platform != "win32" or getattr(app, "platformName", lambda: "")() != "windows":
                return
            applied = taskbar_identity_windows.set_window_taskbar_visibility(
                controller._settings_window_hwnd, not controller.taskbarIconHidden,
            )
            if not applied and root_window.isVisible():
                controller._set_error_message(
                    "无法更新任务栏图标，请稍后重试。", controller._DESKTOP_BEHAVIOR_PAGE_INDEX,
                )

        update_taskbar_visibility()
        controller.taskbarChromeChanged.connect(update_taskbar_visibility)
        for signal_name in ("visibleChanged", "visibilityChanged"):
            signal = getattr(root_window, signal_name, None)
            if signal is not None:
                signal.connect(update_taskbar_visibility)
                if skin_badge is not None:
                    signal.connect(skin_badge.refresh)
        if skin_badge is not None:
            controller.taskbarChromeChanged.connect(skin_badge.refresh)
        app.aboutToQuit.connect(lambda: taskbar_identity_windows.set_window_taskbar_visibility(
            controller._settings_window_hwnd, False,
        ))
        if (
            sys.platform == "win32"
            and os.environ.get("RC003_DISABLE_LIVE_INPUT") != "1"
        ):
            try:
                navigation_runtime = (
                    element_navigation_runtime.start_embedded_element_navigation(
                        app
                    )
                )
            except Exception as exc:
                logging_setup.get_logger(config.config_root()).warning(
                    "element navigation unavailable in main process: %s",
                    type(exc).__name__,
                )
            else:
                element_navigation_control_windows.bind_embedded_element_navigation(
                    navigation_runtime
                )

        linux_control = None
        if install_control is not None:
            linux_control = install_control(app, root_window, controller)
        phone_desktop = _attach_phone_desktop(app, root_window, controller, skin_controller)
        if lifecycle_heartbeat is not None:
            from PySide6.QtCore import QTimer

            def record_visibility(_visible=None) -> None:
                desktop_exit_diagnostics.record(
                    "window_visibility",
                    visibility="visible" if root_window.isVisible() else "hidden",
                )

            root_window.visibleChanged.connect(record_visibility)
            record_visibility()
            lifecycle_timer = QTimer(app)
            lifecycle_timer.timeout.connect(lifecycle_heartbeat)
            lifecycle_timer.start(60_000)
        desktop_exit_diagnostics.record("event_loop_started")
        exit_code = app.exec()
        desktop_exit_diagnostics.record("event_loop_returned", exit_code=exit_code)
        return exit_code
    finally:
        if lifecycle_timer is not None:
            lifecycle_timer.stop()
        original_error = sys.exc_info()[0] is not None
        cleanup_failures = []

        def cleanup(label, callback, *, acknowledgement=False):
            try:
                result = callback()
                complete = result is True if acknowledgement else result is not False
            except Exception:
                complete = False
            if not complete:
                cleanup_failures.append(label)
                try:
                    logging_setup.get_logger(config.config_root()).error(
                        "%s cleanup pending; ownership retained", label
                    )
                except Exception:
                    pass  # A logging failure cannot replace the first error.
            return complete

        if phone_desktop is not None:
            cleanup("phone Bluetooth", phone_desktop.shutdown, acknowledgement=True)
        if skin_badge is not None:
            cleanup("skin taskbar overlay", skin_badge.close)
        cleanup("Mousemaster", lambda: _shutdown_mouse_controller(mouse_controller), acknowledgement=True)
        if not dev_session.is_isolated():
            try:
                _clear_own_settings_minimize_target()
            except Exception:
                pass
            try:
                single_instance.release_settings_window_restore_event(controller._settings_window_hwnd)
            except Exception:
                pass
        controller_complete = cleanup("UI input/background", controller.shutdownForProcessExit, acknowledgement=True)
        bridge_complete = cleanup("bridge", lambda: bridge_launcher.stop_in_process_bridge(reason="process_exit"))
        cleanup("element navigation", element_navigation_control_windows.shutdown_element_navigation)
        if controller_complete and bridge_complete:
            cleanup("WinUHid", _shutdown_winuhid_host, acknowledgement=True)
        else:
            cleanup_failures.append("WinUHid retained for pending input release")
        cleanup("diagnostic admission", _gate_owned_diagnostics)
        cleanup("diagnostics", _shutdown_diagnostics_workers)
        cleanup("diagnostic processes", _shutdown_owned_diagnostics)
        cleanup("audio", lambda: audio_playback.cleanup_retained_portaudio_test_resources(blocking=False))
        if ui_translator is not None:
            app.removeTranslator(ui_translator)
        # Never replace QML/init's original exception with a cleanup exception.
        # Conversely a normal return must not claim successful process cleanup.
        if cleanup_failures and not original_error:
            raise RuntimeError("Cleanup pending: " + "; ".join(cleanup_failures))
