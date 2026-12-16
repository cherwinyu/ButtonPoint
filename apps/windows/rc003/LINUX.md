# ButtonPoint Linux development build

This is an experimental Linux port, **not an all-distributions or physical-RC003 acceptance certificate**. Windows remains a separate backend; timing, gestures, ATVV decoding, audio pre-roll and pointer acceleration use the existing shared engines.

## Install and start

Requires Python 3.10+, a user-session PipeWire-PulseAudio (or compatible PulseAudio) server, BlueZ on the system D-Bus, a previously paired RC003, and administrator-managed access to `/dev/uinput` and the relevant `/dev/input/event*` devices. The physical-key ownership guard needs read access to physical keyboards too. That access is sensitive: configure it deliberately through your distribution's device policy; do not run the application as root or make input devices world-writable.

On Debian/Ubuntu, system dependencies commonly include `libportaudio2`, `libevdev-dev`, `libxcb-cursor0`, `libxkbcommon-x11-0`, BlueZ and PipeWire-PulseAudio. Package names and permission policy differ between distributions.

From an existing Python virtual environment, set `CLICKPILOT_WHEEL` to the path of the development wheel you received and install its Linux extras. The wheel version comes from that artifact. See [source VERSION](src/motedeck/VERSION) for the checkout's version.

```sh
python -m pip install "${CLICKPILOT_WHEEL:?Set CLICKPILOT_WHEEL to the wheel path}[linux]"
python -m motedeck --linux-runtime-check
buttonpoint
```

Runtime check emits JSON and exits 3 if prerequisites are missing. It does not inject input, pair devices, alter permissions, or certify real hardware behavior. The app does not auto-elevate. Select the intended paired remote explicitly; a new physical remote is never silently substituted.

`buttonpoint --background` starts hidden. `buttonpoint --request-exit` waits for both UI and bridge instance locks to release, not merely for an IPC acknowledgment. Login startup uses an owned XDG autostart file. Configuration uses XDG paths, with the existing private-profile namespace; an explicit legacy `LOCALAPPDATA` override is retained for migration and tests.

## Native backend contracts

- BlueZ enumeration is bounded, selected by a stable hashed device identity; Bleak receives a real BlueZ device handle rather than triggering an implicit scan. Existing GATT deadlines and ATVV worker queues remain in force.
- Only the selected Bluetooth remote is exclusively grabbed. Multiple evdev interfaces are aggregated per logical button. Unknown codes or event loss stop the bridge without manufacturing a release click. Physical input ownership is checked before synthetic holds; an unreadable physical state fails closed.
- evdev/uinput injects keyboard, pointer, buttons and wheel. The existing remote pointer engine and its speed/acceleration settings run in process; there is no fake Mousemaster executable or process receipt.
- The application owns `ButtonPoint Virtual Microphone` on the current user's audio server. It does not change default devices, fall back to speakers, adopt another application's endpoint, or unload another application's modules. Select this endpoint in an appropriate Linux voice input application; a Windows WeType/VB-CABLE installation is not a Linux recognition service.
- Diagnostic logs report failure types, not raw Bluetooth addresses or captured keyboard contents.

## Verification and release gates

```sh
python build/check-helper-generation.py
python build/check-linux-tests.py
python -m build --wheel
```

The per-module test runner isolates Qt/global stubs and configuration. Failed tests, errors and timeouts produce a failing exit status. Skips remain separately visible. The Linux CI workflow is added but its remote execution has not been verified in this change.

The development wheel includes QML, photos and the shared device catalog and was tested outside the source checkout. A portable executable, .deb/.rpm/AppImage, and source-distribution rebuild are not promised by this wheel.

## Still blocking full Linux release

Physical RC003 Bluetooth/evdev key maps, reconnect/hotplug, real pointer/IME text insertion and measured latency require hardware acceptance. The test host exposes no Bluetooth adapter, `/dev/input` or `/dev/uinput`; mocks are not that acceptance. X11 and Wayland compositor/desktop integration and supported distributions still need a test matrix.

Windows TSF/UIA/foreground-application matching, global preset hotkeys, Windows-specific driver/recognizer installers, and CoreAudio playback-unmute behavior have not been replaced with complete Linux equivalents. Sending the same key codes is not proof that Linux desktop task switching or IME semantics match Windows. These are open parity issues, not features silently waived or redefined. Do not present this build as satisfying every P0/P1 or preserving measured end-to-end latency until those gates are closed.
