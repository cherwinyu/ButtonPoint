# RC003 Windows project understanding and architecture ledger

> This page keeps the architecture ledger from the upstream import. For the current entry points and platform structure, see the [architecture overview](../../../docs/development/architecture.md). Confirm actual behavior against the [feature modules](../../../docs/development/modules/README.md) and the code.

Historical understanding baseline: 2026-08-22, full source checkpoint `eafd203`, unified
key/voice mapping checkpoint `eaabde8`, global settings-framework checkpoint `addc2b0`,
BLE audio stop-ordering checkpoint `a189a1c`, On-request special-probe checkpoint
`dc82e1a`.
The On-request checkpoint is only for tracing a completed hardware-boundary investigation;
the special program has already been withdrawn.
Current wording review: 2026-09-12; the commits above are not the identity of the latest
worktree or release package.
Key takeover follows section 8.2; the actual passing scope follows the individual entries
in `TESTING.md`.

## Document role

This document is the main project-understanding entry for the independently maintained
MoteDeck Windows client. From source inspection, existing tests, the build and install
chain, and hardware feedback already obtained, it records the background and principles
someone taking over the project later still needs to know. It mainly answers:

1. Why the project exists, and which user problems it is actually trying to solve now;
2. Which processes, threads, modules, and third-party components the software consists of;
3. How physical key actions and voice travel from the remote to Windows applications;
4. Who owns configuration, logs, build artifacts, and runtime resources;
5. Which capabilities already have evidence, and which still need real-hardware verification
   of the current build.

This document does not carry the per-change work log, individual incident investigations,
or release-package hash records. For the course of a specific fault, see `bugs/`; for
maintenance batches, see `MAINTENANCE.md`; for release changes, see `CHANGELOG.md`; for
evidence from a single full review, see `reviews/`. Those materials explain what happened;
this document only keeps conclusions that still affect current project understanding.

When sources conflict, the source code and configuration formats decide implementation
facts, Git decides the code baseline, the current build's hashes decide artifact identity,
and the current on-machine record decides hardware results. This document should be updated
from those authoritative sources; it must not override them in the other direction.
Automated test results and hardware results from historical builds also cannot be inherited
automatically by a new build.

## 1. Project background and current goals

RC003 was originally a Bluetooth voice remote for TVs and set-top boxes. Windows can treat
some of its keys as HID keyboard input, but it does not naturally expose the ATVV Bluetooth
voice stream as an ordinary microphone; some HID usages are also dropped in the Windows
keyboard stack. This project is therefore not a simple “hotkey mapper,” but a local bridge
that connects BLE voice, HID keys, Windows input injection, and audio endpoints at the same
time.

The current target users are people who want to use the Xiaomi Bluetooth Remote 2 Pro /
RC003 as a Windows wireless remote and voice entry. The project currently prioritizes four
outcomes:

- The 13 physical buttons can be recognized, detected, and mapped to Windows actions
  reliably;
- The physical microphone button can not only raise the host voice UI, but also deliver
  actual voice into the input chain the host selects;
- “按住说话” (press-to-talk) is the only official physical voice lifecycle for RC003; after
  the last On-request hardware probe did not receive a start signal, remote tap-to-toggle
  continuous voice and the special program were withdrawn. Every current host entry still
  maps a physical press to a shortcut key-down and a physical release to a shortcut key-up;
- The background bridge is visible, can be exited and restarted, and on failure leaves
  diagnostic evidence that does not leak device identity.

Basic key and voice reliability is the current main line. On 2026-09-11 this machine passed
the fixes for repeated clicks, directional skip, and menu double-trigger; reload of the new
logs, disconnect/reconnect, and cross-machine compatibility still need verification. Version
values follow `VERSION`; matching version values do not mean the source and a local package
have the same contents. Quicker already has an optional URI action outlet, but it is not a
core dependency, and there is no two-way deep integration.

## 2. User workflow

1. The user first pairs the RC003 in Windows, and installs or selects the required audio
   routing;
2. In the settings window, the user selects the RC003 and the voice output endpoint, and
   maintains a press-to-talk shortcut. The physical microphone button can be set to
   press-to-talk or to an ordinary action; other keys only choose an ordinary action or a
   key combination;
3. Settings are saved automatically by responsibility, then the remote service is started;
   by default, closing the window hides it to the notification area and the service keeps
   running;
4. Buttons are recognized through HID/Raw Input and then execute the primary mapping.
   Ordinary actions go to Windows action dispatch; a press-to-talk action on the physical
   microphone button drives both the corresponding shortcut and the BLE/ATVV audio session;
5. The user reopens settings from the notification area, or exits the bridge normally.
   Unexpected disconnects are cleaned up by the supervisor and then reconnected.

A typical voice route is: RC003 -> BLE/ATVV -> Remote Mic decode and playback ->
`CABLE Input` -> VB-CABLE -> `CABLE Output` -> an IME or voice application. VB-CABLE is an
optional external driver, not a built-in microphone that the program installs or silently
configures.

## 3. Current scope and non-goals

Scope from the upstream phase (historical snapshot):

- Pairing and connecting RC003 on 64-bit Windows 10/11, recognizing the 13 keys, and
  mapping actions;
- ATVV voice reception, ADPCM decode, PortAudio output, and optional VB-CABLE routing;
- The physical microphone button HOLD lifecycle, and host shortcuts remembered independently
  per voice program;
- Settings, diagnostics, tray control, portable packages, and Windows automatic checks; the
  installer is kept only for historical maintenance.

Current non-goals:

- Do not tear down and rewrite the BLE, ATVV, Raw Input, Frida, SendInput, and audio chains
  that already exist;
- Do not turn Quicker into a core dependency, and do not build two-way deep integration;
- Do not expand the retained DJI Mic 2 low-level compatibility code into another hardware
  development main line;
- Do not automatically change the system default audio device, and do not silently elevate,
  install drivers, or bypass security software;
- Do not describe results from unsigned candidates, automated tests, or older candidates as
  a full release acceptance pass.

## 4. Origin, evolution baseline, and licenses

- Remote Mic main-project research snapshot: `main` of `HD838A/remote-mic-app` was verified
  on 2026-08-20 as `4d526175817ad2c4c5fbe1650d528c946a3cdbf3`. It is maintained primarily
  for macOS and is not the direct code baseline of this Windows client.
- Current public Windows repository: `HZDavy/MoteDeck` (renamed on 2026-10-20 from
  `HZDavy/windows-remote-mic-app`); the local maintenance history was originally derived
  from `miaomiaozii/windows-remote-mic-app`.
- Windows derivation starting point: `271ed7947eec19c4c691ed3ba97f338461be8051`; the
  internal implementation is based on the Windows RC003 client of the GPL-3.0-only project
  `nijez/open-voice-bridge`.
- Early full-source checkpoint: `eafd203`. That commit only proves the code and automated
  check baseline of the corresponding batch; it does not mean the latest frozen package has
  completed hardware acceptance.
- Current maintenance main line: the Windows client for the Xiaomi Bluetooth Remote 2 Pro /
  RC003.
- Protocol and HID tap reference: commit `8a93f321ac71a602300c6cd77f7256fa4b63068e` of the
  GPL-3.0-only project `xxb26553663-star/remote-bridge-hub`; see `THIRD_PARTY_NOTICES.md`
  for the specific attribution.
- This repository's license: GPL-3.0-only. PySide6, Frida, PortAudio, NumPy, WinRT
  projections, VB-CABLE, and others continue to be handled separately under their own
  licenses and notices.
- Quicker is not a core runtime dependency. The existing URI action outlet must not reach
  backward into the BLE, HID, or voice state machines.
- DJI Mic 2 no longer provides a settings or automatic-diagnostics entry; the device profile
  and endpoint recognition are kept only for old-configuration compatibility, and do not
  reuse the RC003 bridge path.

## 5. Shared terminology

| Term | Meaning in this document |
| --- | --- |
| RC003 | Xiaomi Bluetooth Remote 2 Pro; the project's only current primary bridged device |
| Desktop main process | The unique `RemoteMicRC003.exe` in the current logon session; it holds the Qt window, the notification area, the bridge worker, and element navigation |
| Bridge worker | The worker thread inside the desktop main process that holds BLE, key, and audio resources; it is not a second long-lived process |
| HID/key chain | The path from Windows HID, Raw Input, or HID tap to a logical button and a mapped action |
| ATVV/voice chain | The path from BLE GATT control and audio characteristics to a PCM output endpoint |
| Host | The IME or voice application that ultimately receives the shortcut and the virtual-microphone input |
| HOLD | On a physical microphone-button press, send a host key-down; on physical release, send a key-up; `AUDIO_STOP` is the release fallback when a release edge is missing |
| Historical TOGGLE | A withdrawn toggle-style experimental path; only configuration migration and the `BUG-017` investigation evidence are kept. It is no longer an optional capability |
| Candidate build | An unsigned package that must be bound to a source commit and hashes, and may still be waiting for hardware acceptance |

The internal Python package name `ovb_rc003` is kept for compatibility of existing imports,
startup, and build entry points; it is not a different product.

## 6. Roles of the executables

The frozen directory contains one user entry, `RemoteMicRC003.exe`, whose arguments decide
the desktop role; there is also a `RemoteMicRC003HidHelper.exe` used only by the installer,
permission repair, and the fixed scheduled task:

| Entry | Role | Holds hardware resources? |
| --- | --- | --- |
| No arguments, `--settings` | Qt Quick desktop main program | May hold the window, notification area, bridge worker, and element navigation long term |
| `--background` | Starts the same desktop main program hidden | Same as the no-argument entry, except the window is not shown immediately |
| `--bridge` | Compatibility startup form | Enters the same desktop main program hidden, and requests that the in-process bridge worker start |
| `--request-exit` | Hidden install-maintenance entry | Only writes a one-shot full-exit request and waits for the desktop main process to end |
| `--dry-run` | Module-import check | No |
| `--help` | Help text | No |
| `--diagnose-ble-candidates <result>` | Hidden, bounded BLE diagnostic child process | Briefly holds WinRT BLE enumeration resources |
| `--list-remote-devices <result>` | Hidden paired-device listing child process | Read-only enumeration and a restricted summary; does not pair or open GATT |
| `--rc003-hid-injector --pid ...` | Hidden, restricted injection child process | Briefly holds a handle to the target process |
| `--element-navigation` | Compatibility entry for the old standalone navigator | Kept only for the old startup form; normal product navigation is already embedded in the desktop main process |
| HID helper `--install-task` / `--uninstall-task` | Install or uninstall action started explicitly through UAC | Writes or deletes the Program Files helper and the fixed scheduled task |
| HID helper `--inject` | On-demand admin injection started by the scheduled task | Briefly holds a handle to the independently located and verified RC003 WUDFHost |

The HID helper does not accept a caller-supplied PID, program path, or configuration path.
It only reads the official configuration entry of the current account and strictly validates
the device-selection digest; it does not call configuration normalization or apply other
user settings. After it matches the selected RC003 it may enter a shared host, but report
takeover must still follow the source contract below. Device migration for old non-hot-updated
components still verifies host exclusivity. The scheduled task has no real trigger and may
only run the fixed helper in Program Files with the fixed `--inject` argument. When Windows
reads the task back, it is allowed to fill in a direct, attributeless, empty `Triggers`
container with no content; any child trigger, automatic maintenance, or failure-restart
setting is treated as a broken contract. The target architecture is an unelevated main
program, a bridge worker, and logon autostart; the public build still requires an
administrator start per the temporary home-page requirement. The current task belongs to
the administrator account that is signing in; a standard account cannot borrow another
administrator's credentials and keep calling it without a prompt.

Source runs use `.\.venv\Scripts\python.exe -m ovb_rc003` in the current RC003 directory.
PyInstaller does not analyze the in-package `__main__.py` directly; it uses absolute imports
from the top-level `src/launcher.py`, so the frozen entry does not lose package context.

The desktop main program is a single instance, guaranteed by a per-session Windows named
mutex. A repeated double-click, or an entry from the Start menu, the taskbar, or the
notification area, only restores the existing window; it does not create another set of
windows, tray, or bridge. The bridge worker also holds the old bridge mutex, so that a
historical standalone bridge that has not yet exited during an upgrade cannot seize BLE,
Raw Input, HID, synthesized keys, or audio resources at the same time. Closing the window
by default first releases temporary key capture/detection on the settings page, then hides
to the notification area; the notification area and the bridge worker remain held by the
same process. Only when the user explicitly chooses “完全退出” does the process end all
long-lived resources in the normal cleanup order.

The product-level mutex continues to be exclusive across versions and directories. Each
“version plus executable location” also holds a hashed running-identity mutex, used to
distinguish “the same copy was double-clicked again” from “the user explicitly clicked
another copy.” When a visible start hits another identity, it first acquires the global
handoff mutex, then asks the user and waits for the old version to exit normally. Only one
handoff waiter is allowed in the same logon session. The exit request carries a unique
number for this handoff; only after the old version is confirmed to have exited and that
request has been consumed or safely cleared may the new copy reacquire the product-level
mutex and start. An older version that does not support the request is only brought to the
foreground, waiting for the user to choose “完全退出” from the notification area; it is
not force-killed.

After the desktop main program acquires single-instance ownership and before it creates
the window, it also migrates any leftover historical standalone bridge. Only when the old
service has already stopped normally and the old runtime state has been cleaned up safely
does the current version continue to open and restore the bridge inside the main process.
If stop cannot be confirmed, cleanup fails, or the old service reappears during the handoff,
the new version is blocked from opening and the user is asked to fully exit the old version
and retry.

The installer, the uninstaller, and the Start Menu “Stop” entry use
`application-exit-request.json` to ask the desktop main process to take the same full-exit
path. The current version first handles unsaved prompts, then stops input listeners,
diagnostic tasks, the bridge worker, BLE, HID, voice hotkeys, and audio resources. While
the request is being handled, new bridge starts and automatic recovery are forbidden. If
the request is cancelled, refused, or times out, the installer does not overwrite program
files that are still in use.

The bridge worker is the sole writer of runtime state. The Windows file name includes the
current logon session ID, matching the isolation scope of the `Local\\` bridge mutex. If
the session query fails, it falls back firmly to the current process scope and does not
change the path while running. Schema 2 atomically updates, every 5 seconds, the version
and build digest, BLE connection, Raw Input, HID tap, the voice-key channel, the most
recent key, and voice activity; it does not write device addresses, window titles, typed
text, or voice content. The settings controller is read-only: if it can confirm another
build, or if Raw Input and HID tap both fail clearly while voice is idle, it may recover
normally at most once. A voice-key channel failure only tells the user to restart; it does
not stop the service automatically. An old schema, a lagging heartbeat, or voice in progress
also does not stop the service automatically. After an old service is stopped, state cleanup
first claims the file atomically and then checks the old PID, so that an old process that
is exiting cannot delete state the new process has just written.

`--bridge-from-settings` is only a hidden compatibility flag kept from an old startup
command; it is not a separate running role. When `--bridge` hits an already running main
program, it only writes one short-lived start request, which the existing process consumes.
BLE diagnostics start a child process so that, if a WinRT call hangs, the parent can still
confirm termination, and an uncancellable native call is not left in the desktop main
process.

## 7. Runtime topology

```text
RC003 remote
  |-- BLE GATT / ATVV --------------------------+
  |                                             |
  |-- Windows HID keyboard stack --> Raw Input -+--> RC003App
  |                                             |      |
  +-- HidOverGatt read --> WUDFHost + Gadget ---+      |-- key action --> SendInput / app launch
                                                        |
                                                        +-- ADPCM --> PCM --> PortAudio
                                                                            |
                                                                            +--> CABLE Input
                                                                                  |
                                                                                  +--> host voice input

Desktop main process -- config.json / key_bindings.json -- in-process bridge-worker hot reload
Settings controller -- one-shot key-detection file IPC --- in-process bridge worker captures the next key
Bridge worker -- atomic runtime state + 5-second heartbeat -- settings-page version/channel checks
Bridge worker -- app.log ------------------------- settings page / user diagnostics
Bridge worker -- schtasks /Run fixed task ---------- admin HID helper --> verify and inject WUDFHost
Desktop main process -- Qt event queue ---------------------- embedded element-navigation runtime
```

There are two data chains that are independent of each other and join when the primary
mapping resolves to a voice action:

- The HID/key chain is responsible for deciding which physical button was pressed, and for
  executing the Windows action;
- The BLE/ATVV chain is responsible for opening the remote microphone, receiving compressed
  audio, decoding it, and playing it to the selected endpoint.

The physical microphone key may arrive at the same time from ATVV, Windows F5, Raw Input,
and HID tap. Therefore `app.py` has a cross-source gesture latch and must merge the same
physical press into a single action; that action may be voice, or an ordinary mapping the
user configured for the microphone key. Source edges may overlap, or may arrive late after
the first source has already been released; both cases must be folded inside a bounded
protection window, and a late source must not be mistaken for the next click.

Voice sessions are arbitrated by recognized remote input and ATVV audio state; an F5 from
an ordinary physical keyboard must not be treated as remote-voice authorization. A source
must match the corresponding press and release; a late or stray edge must not be treated as
the next operation. The historical scheme of a dedicated old F5 hook is no longer the
current takeover entry; see section 8.2.

## 8. Key and action mapping chain

### 8.1 Input sources

`raw_input_windows.py` registers and reads Windows Raw Input, parses standard keyboard
events, and matches the RC003 device. The Windows keyboard stack drops some usages, such
as Back, Volume Up, and Volume Down, so `frida_compat.py` provides an optional HID-over-GATT
tap to fill in the missing reports.

The HID tap's loopback TCP client is a Frida Gadget running inside a verified target
`WUDFHost.exe`. The server checks the TCP client process PID through `GetExtendedTcpTable`;
if it cannot confirm the PID, or the PID is not the WUDFHost just verified, the connection
is closed before any message is read. Logs record a fixed reason code, a correlation number,
the PID, counts, and necessary system/component fingerprints; they do not write device
paths, Bluetooth addresses, or input text. The scope of ordinary failure logs and of
optional per-report diagnostics is described in `MAINTENANCE.md` under
“HID 拦截失败日志补全”.

In the frozen installed build, the unelevated bridge worker invokes a pre-registered fixed
scheduled task; the administrator helper relocates the RC003 WUDFHost itself, enables debug
privilege, rechecks the process name and the fixed Gadget hash, and then injects. The
unelevated source entry uses `hid_source_injector` to start a fixed, short-lived authorized
child process: it uses the parent process's actual interpreter and the fixed launcher, and
validates the same user, session, process birth time, and image over an independent named
pipe. Only the fixed start/result/received exchange is used. It does not accept an execution
path or arbitrary commands, and it does not install a task; it follows the target, privilege,
and hash verification above. Authorization wait, execution, and result confirmation all have
time limits; a late authorization after cancel must not start injection, and the child exits
on its own when the parent exits or the pipe breaks. Cancel, failure, or authorization
timeout leave an explicit state until the user clicks “重新授权” on the device page; they
are not retried automatically when the host changes. A source process that is already
elevated, or a portable build that was started manually with administrator rights, keeps
the existing direct injection child process. If the helper, the task, the hash, or the
Gadget connection is not as expected, the tap fails explicitly and does not fall back to
unverified injection.

### 8.2 Deduplication and native-key ownership

The same key may be reported by both the HID tap and the Windows native keyboard path. If
both paths keep propagating, the user gets both the native character/function and the mapped
action at the same time. The current official ownership point is no longer a generic
low-level keyboard hook that cannot see device identity: inside the already verified RC003
`WUDFHost.exe`, the Frida Gadget saves the original report at the UMDF output-copy entry of
`NtDeviceIoControlFile` and clears the usage. The currently confirmed conditions are IOCTL
`0x80018483`, 8-byte metadata, operation=2, selector=1, and a 9-byte report. The clear must
happen in `onEnter`, because the kernel has already copied the source buffer before the call
returns; the old `onLeave` clear was too late to stop the original key. Only after a
successful return is the saved report handed to Python, which continues to use gesture
deduplication and mapping; if the copy fails, the source buffer is restored and that report
is not dispatched.

Protocol 4 adds source-capability version 1, and fixes the helper generation at 12. The
production client requires the new capability and sends the selected digest; it must not
treat an old script with the same protocol number as supporting device selection. The source
observation entry reads the actual `DeviceIoControl` import slot of WUDFHost; it must not
be fixed on KernelBase, and a Frida-derived import address must not be treated as the
in-slot address. The target must correspond to a same-name export of Kernel32/KernelBase,
or to the same-name entry that Windows actually resolved. If the slot is missing, out of
range, ambiguous, or the target cannot be verified, the entry is not guessed, and the
original source-rejection and exclusive-compatibility boundaries remain in effect.
Observation happens before the system wrapper rewrites the caller's registers, and must
still fully verify the host call site, the device object, the control handle, and the
selected identity. The `DeviceIoControl` call site uses the Windows function unwind table
and the actual instructions to determine the device-object register and the control-handle
field; it only read-validates the QueryInterface IID comparison of the WUDF device-stack
interface and the pure field getter in slot 31. That getter may return Device Parameters,
so NtQueryKey is used first to verify the full instance path under
HKLM/SYSTEM/ControlSet/Enum: the instance root is read directly, and a Parameters subkey
is opened only with KEY_QUERY_VALUE against its own instance root to read ContainerID, then
any handle opened by this path is closed. Other paths and deeper subkeys are refused; a
same-name value inside the Parameters subkey, or a search of other device identities, must
not be used. It does not depend on C++ RTTI, does not call unknown C++ methods, and does not
guess the source by value, time, name, or enumeration order. The digest matches
`remote_selection.container_key`; the raw ContainerID is not persisted or logged. Helper
script preparation and host hot-update complete asynchronously; an old handshake inside the
first-injection deadline stays disabled and waits for a replacement connection, without
reinjecting or extending the deadline. A timeout is still treated as an old-capability
mismatch, and the real migration limits of old components are unchanged.

The outer call and the inner copy are associated by thread stack, handle, input/output
pointers, and length. Non-selected sources are filtered before report reads, original-text
diagnostics, candidate occupancy, and clearing. A first candidate of the selected source is
not modified; the client binds after it has rechecked the host. If the device object cannot
be parsed, only a re-verified exclusive-host compatibility path is kept; if a second device
appears during candidacy, that compatibility candidate is revoked, and the same connection
is kept waiting for source proof of the device. A shared host cannot use the exclusive
fallback. If an old hold has already entered Windows, the code waits for its complete
release and then takes over the next operation. Handle close, selection change, lease expiry,
or loss of contact invalidates an old binding; if a bound source cannot be verified, the old
gesture is cancelled, an unknown release action is not completed, and the service is not
restarted for that reason. Source-failure logs only store a fixed stage code and a Windows
error code. The original boundaries of copy-failure restore, dual-input suppression, and not
interfering with other keyboards are unchanged.

This scheme continues to use the existing administrator helper and Frida. It does not
install a new filter driver, and it does not modify Windows Bluetooth configuration or host
pooling settings. It depends on already verified Windows internal copy semantics, and is not
a public interface that Microsoft promises to keep stable. A Bluetooth version number alone
cannot decide compatibility; a different machine must check the Windows/driver chain and
real reports. Unsupported instructions or interface layouts are rejected safely. Shared-source
isolation verification is in `CHECK-HID-SOURCE-001`, and that still does not mean
cross-machine testing has passed. On 2026-09-11 this machine confirmed that the duplicate-
input fix was effective; on 2026-09-12 the close-out was recorded at the user's request.
Specific evidence and unverified boundaries follow `CHECK-HID-COPY-001`. The new logging
component still needs a separate load verification; an expected script version must not be
passed off as the loaded version.

All keys use the same degradation rule: custom single-click, double-click, and long-press
are executed only when the HID tap has confirmed takeover of the original report. Old remote
combo configurations are kept only for compatibility and are not executed. When the tap has
not taken over, all custom key mappings are disabled and only the original Windows key
operations are kept, so that original and custom operations are not executed at the same
time. Raw Input then only tracks physical edges that have already reached Windows, and does
not execute mappings. When the tap goes from `READY` to lost or abnormal, the application,
inside the same input-arbitration lock, first cancels active gestures and completes release
for every claimed key, then revokes tap ownership. On recovery it waits for a complete
release before taking over again, so that a last press without a matching release cannot
cause auto-repeat, a half chord, or a stuck state.

The old implementation used a global F5 hook to handle the native microphone key; “every
physical F5 is swallowed while the bridge is running” must no longer be described as the
current contract. The current `VoiceKeyPhysicalizer._hookproc()` maintains physical state
and tagged voice-injection edges, and keeps the old direction-ownership handling; protocol 4
does not register that old-direction window. Suppression of native remote reports is based
on the earlier intercept in this section. The device mapping of F5 to `mic` in Raw Input is
still kept; that must not be taken to mean the hook can identify the device source of an
arbitrary F5, and F5 must not be automatically converted into a host shortcut.

### 8.3 Physical signatures, gestures, and actions

`raw_input_windows.physical_signature()` composes a signature from portable keyboard/HID
fields; the signature does not include the device interface path. `physical_bindings` can
learn an unknown signature as a logical button.

`button_gesture.py` makes a pure state-machine decision among single-click, double-click,
and long-press. Long-press is uniformly sustained: while the key is still held, only that
key's own key-down is sent again, with no key-up, so the system and the foreground program
see a continuous pressed state. Connection cleanup increments the generation and cancels
timers, so a delayed callback from an old connection cannot produce an action after
reconnect.

`key_mapping.py` stores semantic actions, not UI text. `app.py` then hands the semantic
action to:

- `win32_input.py`: batched `SendInput` for ordinary keys, chords, media keys, and mouse
  clicks/wheel;
- `action_executor.py`: starts an already resolved application with an argument array,
  without going through the shell;
- The dedicated voice state machine: it only accepts `VOICE_HOLD` as the primary action of
  the physical microphone button, and handles press and release edges immediately, without
  waiting for a double-click or long-press decision.

Scan codes for ordinary key sends are built uniformly by `win32_input._build_input_array`:
an existing physical-key table makes the identity of left/right modifiers, the navigation
block, and special keys explicit; other ordinary keys are completed through the Windows
extended mapping and keep the E0 mark. An E1 that cannot be represented, or a mapping
failure, keeps a virtual-key fallback; multimedia keys keep their existing path. The numeric
keypad still keeps virtual-key send semantics when an extra scan code is attached, so that
NumLock does not change an already configured numeric action. Dedicated voice senders keep
their existing contracts and are not rewritten because of ordinary-key scan-code completion.
The corresponding verification is `CHECK-KEY-SCAN-001` in `TESTING.md`.

When the microphone key is configured as an ordinary action, single-click, double-click,
and long-press can still be used. Behavior while a key with no configured long-press action
is held is split by injection backend (2026-10-19): arrow keys, Backspace, and volume keep
repeat under `SendInput` (the default). The first tap sends one complete down+up, and each
later repeat replays the same complete tap, because `SendInput` injection does not trigger
Windows native typematic auto-repeat. Only `Interception` (driver-level) stays sustained:
while held, only that action's own key-down is sent again, and a single key-up is sent on
release, because the driver level simulates a Windows long-press. Wheel, custom chords, ESC,
the menu key, and other actions that are not in the arrow/Backspace/volume list remain
uniformly sustained: they keep sending their own key-down, do not replay a complete tap, and
do not send a key-up while held. Element navigation is still treated as taps. Only a key
with an explicitly configured long-press action switches to the other action at the
long-press threshold.

Configuration migration first runs product-boundary normalization. An old toggle-style,
non-microphone-key voice, or secondary-gesture voice marks the whole corresponding key as
disabled, and stops executing that key's single-click, double-click, and long-press together,
until the user reselects in the UI and the UI saves automatically; it is not silently
converted into press-to-talk.

Mouse actions use the physical left, right, middle, X1, and X2 Win32 flags, and do not
follow primary/secondary button swap. The wheel sends one `WHEEL_DELTA` at a time. A click
only operates the current pointer; it does not take over a local mouse hook, and it does not
change element navigation's positioning and click algorithm.

Hot reload of key mappings is serialized by an independent mapping lock. Single-click,
double-click, long-press, auto-repeat, ordinary microphone actions, and remote chords hold
the current mapping from the physical press; a timer callback that has already been produced
but not yet executed also counts as an active gesture. A new configuration replaces the
running mapping only after the voice state and all ordinary gestures are idle.

If `SendInput` succeeds only in part and a compensating key-up or mouse-up also fails, the
application keeps the specific keyboard combination or mouse button that is still “owed a
release.” The next action, BLE cleanup, and final exit all try a safe release first; no new
action is injected until that is done. The wheel has no sustained pressed state and does not
enter the owed-release ledger.

Element navigation's mouse input has independent ownership: before the pointer must move,
the five physical mouse buttons are checked, and no move happens if any is held. Click press
and release are submitted in the same batch and the count is confirmed. If a compensating
release is still unconfirmed, the specific button is retained; later clicks, wheel, leaving
navigation, and process stop all retry first, and mouse operations do not continue until
that is done.

On 2026-10-02 the navigation host holds an independent
`WinDLL("user32", use_last_error=True)` for each running instance, and does not declare
navigation-private `INPUT` types on the DLLLoader cache used by the ordinary sender; the
same structure size does not mean ctypes types can be interchanged. An exception in a single
coordinate probe or parent-node query only abandons that point and continues with the other
existing safe points; child-action avoidance, hit verification, and the left-click semantic
fallback are kept, and an unverified rectangle-center click is not added.

On 2026-09-14, navigation of the application's own window gained local reception.
`_LocalNavigationInput` reuses the original navigation action table and queue: it receives
only when navigation has taken over, the target PID is itself, and the actual foreground
equals the scan root window. After a remote semantic mapping is accepted, it is no longer
injected into the system; custom chords and external windows keep the original send/hook
path. The settings controller's Qt keyboard branch sits after capture/detection, as a
supplementary entry for window-message input; input already swallowed by the global hook
does not enter that branch. Qt press/release ownership is separated from RC003 raw-edge
association; a claimed release after exit still completes cleanup, and ordinary characters
or modifier combinations are not claimed as navigation.

The remote receiver reads input after validating the driver layout and the selected adapter
address.
On 2026-09-28 the source became compatible with model A's 8-byte internal key codes and
model B's 2-byte Consumer usages; the latter is converted into the existing internal format
and then handed to the same `HidButtonReceiver` to handle press, repeat, and release.
Unknown usages are not mapped, and the Windows buffer is not modified. A same-host downstream
copy count continues to be diagnostic only, and cannot replace source proof of the selected
address.

## 9. Voice chain

### 9.1 BLE connection and the ATVV protocol

`ble_transport_winrt.py` uses WinRT to enumerate paired BLE devices, and connects to the
ATVV voice service through UNCACHED GATT queries. The production entry first filters by the
user-selected ContainerId digest and only connects the unique matching RC003; if the selected
device disappears or its identity is ambiguous, it fails closed and does not probe or switch
to another device. The digest and the persistence contract are held by `remote_selection.py`.
A Raw Input interface obtains the ContainerId through PnP properties, and HID host location
obtains the same identity through the node ContainerID. If an internal report source inside
a shared host cannot be verified, takeover is still refused and `selected_device_shared_host`
is shown; that is not the same as requiring a computer restart. The independent diagnostic
path that does not receive a selection parameter keeps the old multi-candidate ATVV probe;
production bridging must not use that path.

The independent entry `SelectedDevice.open_voice` enumerates the selected device's live GATT
services; the service query waits at most 10 seconds. The direct WinRT path first creates a
`GattSession` for the selected device and enables keep-alive; after the service query it
confirms that the session is active. Session creation and the active wait are each capped at
5 seconds. It selects the unique TX/AUDIO/CONTROL by the full ATVV UUID, verifies interface
properties, subscribes with the actual characteristic objects, and routes by the actually
declared handles. It does not need model A's fixed numbers, and it does not compute ATT value
handles. The old raw ATT capture path still requires model A's verified layout.
`SelectedDevice` holds the enumerated service objects and the session; on stop it unsubscribes
first, then releases the services and the connection. Discovery, negotiation failure, or
cancel also run cleanup. If closing a service or session fails, the references are kept so
final cleanup can retry, and the failed state forbids reopening. Ordinary keys, heartbeats,
and stop handling continue to run independently.
If the first service query times out or returns unreachable, one cached-interface lookup may
be added for diagnosis; a cached result does not enable voice. If the first session/connection
times out or the service is unreachable, the HID worker retries once only after selected
ordinary-key activity has appeared in the same run. It does not retry unknown-layout,
permission, or capability-negotiation failures, and it does not restart the Bluetooth adapter.
Ordinary keys, heartbeats, and stop requests continue to be received during an asynchronous
query. The current source and device-under-test boundary is
`CHECK-REMOTE-B-VOICE-SESSION-001`. This round of connection and interface changes has entered
the `.79` local test package; the old `.78` package corresponds to the earlier
`CHECK-REMOTE-B-CONSUMER-VOICE-001`.

After connection, the main characteristics are:

- TX: the host sends capabilities, `MIC_OPEN`, and `MIC_CLOSE`;
- CONTROL: the device sends capabilities, the microphone button, and audio start/stop;
- AUDIO: the device sends ADPCM frames.

Control and audio enter separate bounded queues. A control-queue overflow is a hard error
that makes the protocol state unprovable: it stops the worker and requests reconnect. When
the audio queue is full, only the oldest audio is dropped and counted, so an audio flood
cannot squeeze out control events such as closing the microphone. Notifications of both
queues share a monotonic sequence number; sequence allocation and enqueue are protected by
the same producer lock. Ordinary control still has priority, but `AUDIO_STOP` must first
drain earlier audio of the same connection generation and with an earlier sequence number;
otherwise the decoder would close first and mis-classify already received trailing packets
as late data.

### 9.2 Decode, statistics, and output

`atvv_protocol.py` implements capabilities, commands, and IMA/DVI ADPCM decode;
`atvv_session.py` manages the session id, decoder reset, sync, late-audio protection, and
privacy-safe PCM statistics. The statistics only include numeric values such as frame count,
sample count, peak, energy, and zero crossings; they do not save or transcribe voice content.

`audio_playback.py` uses `sounddevice`/PortAudio to open the output endpoint the user
explicitly selected:

- WDM-KS is rejected;
- For same-named endpoints, WASAPI is preferred, then DirectSound;
- A real open/start/stop/close preflight is required before settings may be saved;
- 16 kHz mono PCM is converted in sample rate and channels according to endpoint capability;
- If closing the stream fails, the object reference is kept, and later cleanup keeps
  retrying.

`audio_playback_worker.py` maintains a 64-frame bounded FIFO between the BLE decode callback
and PortAudio's blocking write. The PCM callback only makes an immutable copy and a fast
enqueue. Audio stop uses a FIFO barrier, and host wrap-up runs only after the blocks before
the barrier have been written. A full queue, a write failure, or a barrier timeout stops
this round of forwarding and requests reconnect. Cleanup must stop the playback worker first;
the sink it may still be using must not be closed or dropped while the worker has not
stopped.

The output endpoint is usually `CABLE Input`, and VB-CABLE then exposes it as a recording
endpoint for an IME or voice application. The software does not silently install the driver;
the settings page may start the bundled, hash-verified vendor installer only after the user
explicitly confirms.

### 9.3 Host voice actions

`voice_controller.py` only decides the physical hold state and does not operate Windows
directly: a microphone-button press produces a logical key-down, and a physical release
produces a logical key-up; if Windows does not provide a release edge, the device's
`AUDIO_STOP` is the fallback for the same end edge. Sogou, WeType, Doubao, and custom
press-and-hold programs all receive the press and release of the same physical session.
The shortcut and backend actually sent this time are saved at runtime; a settings change
must not send the old session's release to a new combination.

Voice input has two modes (2026-10-20). **Mode 1** uses the remote's built-in microphone,
and only the remote microphone button is allowed to trigger Voice 1: `voiceSlotEditable()`
makes Voice 2 read-only on the settings page, and the buttons page refuses to put a voice
action on a non-microphone key. Mode 1 only supports long-press, and **injects on press and
ends on release** (2026-10-20 redo 8 removed the 0.55-second short-press guard): the three
trigger paths—HID physical edge, ATVV `MicButtonPressed`, and `AudioStarted`—all issue the
shortcut key-down at the instant of press, so the host IME pops up with zero delay. Release
is inferred from physical release or `AudioStopped`, and a key-up is supplied immediately;
in mode 1 a short press is always judged as CLOSE and is not latched (the remote only sends
audio while held, so latching would show the UI as recording with no sound). The cost is
that a short press makes the IME receive a very short press. The compensation is the optional
`voice_short_press_dismiss` (default `False`, the Voice page “短按补偿” switch): when it is
on, a mode-1 short press, at release, supplies the same shortcut once more in **the rhythm
of a human double-click**, forming an automatic double-click of
down/up/[90 ms]/down/[30 ms]/up, so the IME closes the panel that just appeared (2026-10-20
redo 10 correction: previously the supplement finished within 3 ms after release, and under
driver-level injection the IME panel had not really been created yet, so the second key was
swallowed as a repeat event, and on hardware the compensation appeared not to work). The
supplement is scheduled as a delayed timer by `_dismiss_short_voice_press_locked()`; when
the timer fires, it rechecks inside `_voice_shortcut.lock` that “it is still mode 1, the
switch is still on, there is no new hold session, and no physical source is still pressed”
before pressing, then separately schedules a 30 ms hold release timer. The release timer is
not cancelled by the next short press, so a key that was pressed for the supplement is always
released. When the supplement is pressed, that key's own `inject_mode` is passed explicitly
to `_release_voice_shortcut_edge_locked()`, so down/up travel as a pair through the same
backend (`SendInput` or driver-level) and no longer depend on `pending_inject_mode`.
Long-press is not supplemented, and mode 2 does not participate. Both release paths—physical
release and `AudioStopped`—are called once after the short-press judgment (`LATCH` is forced
to `CLOSE`).
**Mode 2** uses the local microphone: `local_microphone_windows.py` captures with
`sounddevice.RawInputStream` (16 kHz mono int16, 480 samples/block) and hands each block to
the same `_on_pcm_frame` playback/resample chain. At runtime it discards remote PCM and does
not send `MIC_OPEN`/`MIC_CLOSE`. Voice 1 / Voice 2 may be bound to any key, and the short-press
latch and long-press hold semantics are unchanged. The mode is saved in `config.json` as
`voice_input_source`, `voice_local_input_device`, and `voice_short_press_dismiss`; in mode 1
the device name is always normalized to empty.

The `VoiceGestureLatch` state machine in `voice_gesture.py` distinguishes short-press from
long-press (corrected 2026-10-19): ATVV `MicButtonPressed` has only a press and no paired
release opcode, so when there is no HID physical edge, press and release are inferred entirely
from the BLE audio lifecycle. Both an ATVV claim and an `AudioStarted` fallback claim advance
`on_press()`. `AudioStopped` is judged by `on_release()` when “held and no physical voice
source is pressed”—if the press duration is less than `DEFAULT_TAP_MAX_SECONDS` (0.550 s) it
is a short press, enters `LATCHED`, and keeps the microphone open until a second physical
short press ends the session and closes the microphone through
`_close_latched_voice_session_locked`; if the threshold is reached it is a long press, and
release closes the microphone. Previously that path did not call the gesture `on_press`, so
a short press could not latch. Latch is used only for **mode 2** (local microphone); mode 1
forces a short-press `LATCH` to `CLOSE` on both release paths, because the remote only sends
audio while held, and latching would show the UI as recording with no sound.

An injected key-down does not trigger Windows native typematic auto-repeat; that is the same
for `SendInput`, `keybd_event`, and Interception. Therefore, after a key-down has been issued
and the key is still held, `voice_shortcut_session.py` actively resends the same shortcut's
key-down at the system keyboard repeat rate (`SPI_GETKEYBOARDSPEED`, clamped to 20–65 ms),
press only, no release. The first resend delay is aligned with the 0.550 s long-press
threshold, so a short press is not mistaken by the IME for a long press. Key-up, release,
cancel, or a send failure all stop the resend timer first. The resend goes through
`key_repeat` and skips the “physical key is already down” pre-check, so its own injection is
not treated as a physical key.

The WeType hold backend has its unique shortcut session held by `WeTypeVoiceControl`. After
the IME is first activated and before keys are sent, it takes a Core Audio capture baseline,
reuses `CaptureWatch` to filter by the WeType recording process and the endpoint/session
instance, and confirms open-mic only for a new, unique active capture that appeared in this
round. It no longer uses privacy history, or automatic switch / release-and-repress, to
judge start. The old observation handoff and the new baseline share a wait budget of at most
250 ms, then it continues along the original baseline until this round is confirmed or ends.
In the first 0.5 seconds it fast-checks at most 10 times; after that each check is at least
250 ms apart, and it does not exit on its own at the 3rd second. A read failure, a baseline
timeout, an already-active session, and an identity ambiguity are all unknown. One controller
has at most one observation thread. Release wake of capture and mute observation waits; a new
round waits a limited time for the old thread to exit, then takes the pre-send baseline.
If the native read is still blocked, unknown is kept; there is no concurrent query, and an
old result is not used to confirm. Observation does not trigger stop; the original release,
device stop, disconnect, exit, and the 120-second safety still own cleanup. WeType hold mode
still requires ready within 9 seconds, and does not accept a late confirmation after timeout.

When there is sound and a normal release but WeType open-mic is unknown, the run result is
`host_unconfirmed`; it is not marked `host_start_failed` or success. Real send/release
failures and no audio are still expressed separately. Confirmation publication and generation
switching are serialized, and the audio-end and cleanup callbacks share one final-result
judgment. The mute baseline is also taken before keys are sent; only after this round's new
capture is confirmed does it restore, once, inside a short start window, a previously unmuted
playback session of this process on the same endpoint and instance. Restore is serialized
with release. Unknown, originally muted, session replacement, an old generation, or after
stop cleanup are not restored. Specific feedback evidence and the manual boundary are in
`CHECK-WETYPE-HOLD-INTERRUPT-001` in `TESTING.md`.

Chatterfly keeps the internal `chatterfly_hotkey` identifier; actual control is held uniquely
by `ChatterflyVoiceControl`: it calls the host's existing WM_COPYDATA protocol 1, command 2
to start and 3 to end, and does not simulate keys. Xiaomi hold shares this owner. Before
start it refuses an already existing floating window; it freezes the IPC HWND, PID, process
creation time, and local generation, and keeps a query handle. A message receipt only proves
transport; ready / allowing PCM and MIC_OPEN are published only after the background has
observed this round's new floating window. The wait does not occupy the caller's voice lock.
After cancel, a bubble that arrives late inside the observation deadline is cleaned up; an
end is not blindly sent to a session that was not observed. Stop is sent only once, and
completion is confirmed by disappearance of the original floating window. A normal wait for
close keeps cleanup responsibility but does not mis-report failure or trigger reconnect;
only a timeout reports end failure. A replaced process or window is not taken over. The host
protocol has no session-ownership identifier, so a seamless manual handoff that reuses the
same floating window in the same process cannot be fully recognized; this race is not
promised to have been eliminated. It does not inject into a third-party process, and does
not modify third-party configuration or system hotkeys. Specific native verification and
the real-host boundary are in `CHECK-CHATTERFLY-001` in `TESTING.md`.

Settings capture still shares key-name parsing between the low-level capturer and the Qt
fallback. An injected VK_NONAME background-check signal is passed through at the low level,
and the Qt fallback also does not treat that reserved key as a user shortcut; other normal
remotely injected keys still keep capture capability.

The last On-request hardware diagnosis of the remote tap-to-toggle continuous-voice experiment
has been completed; after negotiation succeeded, a physical `START_SEARCH` was still not
received. Therefore that physical runtime path, the settings item, and the special program
have all been withdrawn, and no host adapter layer may offer toggle-style voice again.

`app.py` enforces this order:

1. Verify that a BLE session exists;
2. Release any historically leftover hotkeys;
3. When starting voice, first verify and open the playback endpoint;
4. Deliver the hotkey, or Chatterfly's start command, to the host first;
5. An ordinary backend allows `MIC_OPEN` after a successful key-down; Chatterfly must also
   confirm that this round's floating window has appeared.

When releasing a voice shortcut fails, only one backoff retry is kept; an old owed release
is handled before a new session starts. Disconnect, stopping the service, a normal full exit,
and the 120-second safety all release again the keys the bridge actually holds. When Task
Manager force-kills the process, in-process code has no chance to run; that remains a known
very-low-probability risk per an already confirmed decision, and no external watchdog is
added.

### 9.4 Doubao compatibility layer

The optional `DoubaoPhysicalizer` in `doubao_rpc.py` installs a Frida callback hook only on
an `ImeService.exe` with a fixed name, a fixed install directory, and a matching SHA-256.
The SHA-256 of the currently verified version is
`94B17BDCA571AC3CD2DAFA687B4CB8E3A789CDA9D044276483003B0A9E8F77A6`, and the keyboard-callback
RVA is `0x7426C0`; an unknown version stops this round immediately and does not guess
addresses. The hook only handles injected edges that this bridge sent for Doubao's current
shortcut and that carry the dedicated mark; it does not change other keys. Right Alt is still
the default for a new configuration, but at runtime the actual combination automatically
read, or manually captured and saved by the user, is used. An automatic key-order test cannot
replace hardware acceptance of UU remote and the target IME.

The compatibility layer only handles host actions issued after the voice state machine in
`app.py` has already taken ownership. Legacy F5 itself is not converted into right Alt or
another voice shortcut, so there is no second host-key sender between the compatibility
layer and the F5 suppression path.

A Frida script/session reference is cleared only after unload or session detach succeeds.
A successful session detach already proves that its script is no longer held by the session;
a script-unload error alone must not permanently mis-classify the compatibility layer as
“still needs cleanup.”

### 9.5 Investigation of Sogou local internal IPC (not implemented)

On 2026-08-24 a read-only verification was done of Sogou IME `16.6.0.4777` and the voice
component `1.0.1.3272` installed on the current machine. Evidence came from
`out/main/chunks/NativeIPCService.win32-D7_cisol.js` and `out/main/index.js` inside
`Components\ai_voice_input\1.0.1.3272\bin\resources\app.asar`, and from Sogou's runtime
logs that day. The current version creates a 0-size hidden window titled
`SogouVoiceInputWnd`; that string is the window title, not a fixed window class name. The
window listens for `WM_COPYDATA`, where `dwData=0` means a command-line message, and the
body is UTF-8 decoded and then parsed as arguments.

Sending `--from=hotkey` enters Sogou's own toggle path: when idle it switches to start, and
when recording it switches to end. In the current code, no separate external “start,”
“stop,” or recording-state query command was found, and there is no result receipt that can
prove recording has actually started or ended. Therefore sending once on press and once on
release can simulate press-to-talk only when both messages are neither lost nor duplicated
and Sogou has not changed state on its own; if any condition fails, the state may invert,
for example starting recording on release instead.

`WM_COPYDATA` is an inter-process message sent to a local window handle; it cannot travel
from a controlling computer through UU directly to another controlled computer. This path
can be used directly only when Remote Mic and Sogou are on the same Windows computer and in
the same interactive session; across computers the controlled side would need another
receiving program. It also only bypasses shortcut triggering; it does not solve a silent
audio endpoint, input-box compatibility, or text committing to the screen.

The current decision is to keep the investigation facts and not enter product implementation
for now. This time no test message was sent to Sogou, and real latency, missed/duplicate
sends, Sogou hang or restart, different privileges, upgrade compatibility, and UU two-end
deployment have not been verified.

### 9.6 Sogou process confirmation and voice-result diagnostics

The current implementation does not use the private window messages in 9.5, and no longer
calls `--auto-launch` warmup. After Sogou and a custom program are started from the settings
the user saved, the target process is only confirmed within a short deadline. Before each
Sogou voice press, it waits at most 0.6 seconds to confirm a real process; if the process
does not exist, this round stops, and no shortcut or `MIC_OPEN` is sent. The program does
not check for a visible window, and it does not start again or resend the user shortcut for
the sake of a readiness judgment.

Unified result diagnostics read the foreground PID, the window/focus control class name, and
`WM_GETTEXTLENGTH` before and after the host shortcut; a single text-length query waits at
most 20 ms. It does not read the window title or text content, and it does not automatically
resend, paste, or change IME settings because focus or length did not change.
If this is re-evaluated later, an isolated probe and a timed send should be done first, then
normal switching, a single miss, a single duplicate, a mid-course self-stop, and a version
change should be verified separately; the existing host-shortcut logic must not be replaced
before explicit user confirmation.

## 10. Settings, configuration, and hot reload

The runtime directory is fixed at `%LOCALAPPDATA%\RemoteMic\RC003`:

| Path | Contents |
| --- | --- |
| `config.json` | Device selection, gain, retries, press-to-talk shortcuts, output endpoint, voice-input mode, and local microphone |
| `key_bindings.json` | Primary/secondary gesture actions and portable physical-signature mappings; also represents the “全局” profile |
| `app_profiles.json` | Application profile library: one “全局” profile plus several per-application override profiles, plus a mark for the currently effective profile |
| `logs\app.log` | Rotating runtime log |
| `logs\hid-helper.log` | Administrator key-component result written once by the ordinary main process and closed immediately |
| `bridge-runtime-status-s<会话 ID>.json` | Bridge heartbeat, connection, and input-channel state for the current Windows logon session |
| `key-detection\` | One-shot key-detection IPC valid for at most 30 seconds |
| `application-exit-request.json` | One-shot full-exit request used by install, uninstall, or an explicit stop |
| `updates\<版本号>\` | A verified installer or portable ZIP; `.part` exists only temporarily while a download is unfinished |
| `captures\` | Privacy-safe JSONL generated when the user explicitly runs a diagnostic tool |

Both JSON files use, per file, a temporary file, flush, `fsync`, and `os.replace` atomic
replacement. When the settings page saves both files, it goes through
`config.save_settings_pair()`: it first validates both structures and privacy fields, and if
the second save fails, the first file is atomically restored from the original bytes. That
way an ordinary file-in-use, permission, serialization, or replace failure does not leave a
mixed version.

`app_profiles.json` is managed independently by `AppProfileStore` in `app_profiles.py`, and
likewise uses a temporary file, flush, `fsync`, and `os.replace` atomic replacement. The old
`mapping_presets.json` (versions 1–3) is atomically migrated to `app_profiles.json` (current
version 5) on first read, and the original file is kept as a backup. From version 5, each
profile also carries the `voice_input_source` and `voice_local_input_device` from the time it
was saved; applying a profile also switches the voice mode and microphone. The list row is
produced by `mode_tag()` as “模式1” or “模式2 · <麦克风>”, and `display_label()` is composed
as “名称（标签）”. Under mode 1, `voice_conflicts()` lists voice actions on keys other than
the microphone key (including Voice 2) one by one; apply is rejected as a whole and the live
layout is left unchanged. “导出全部” goes through `export_library()`, in the
`RemoteMic.profile-library` format (version 1), includes the current global mapping, the
global voice mode, and all profiles, and refuses to write into the data directory. Profile
resolution is “global as the base + a hit profile as the override”: when the foreground
process basename case-insensitively exactly matches an application profile, the keys defined
by that profile override the global ones, and undefined keys fall back to global. “全局” is
not another snapshot; it is a projection of the live `key_bindings.json`.

The “按键” page uses “完成” in the edit dialog as the commit boundary: primary-action,
double-click, long-press, and note changes inside one dialog are merged into one automatic
save; restoring built-in defaults after confirmation also goes through the same save chain.
While bridge start, endpoint preflight, driver operations, or voice-shortcut writes are
occupying the save path, disk write is only deferred; UI edits are not discarded. On failure
the dirty state is kept and an explicit retry is opened; if another edit happens during save,
the old candidate is voided and the latest revision is saved again.

A boundary note: ordinary NTFS file APIs do not provide crash-atomic commit of two files
together; an extreme power loss is still not equivalent to a database transaction. The
current design addresses observable runtime write failures, and confirms final content by
reading it back. If crash transactions are needed in the future, an explicit journal/schema
revision should be introduced, rather than stacking more temporary-file techniques.

The bridge hot-reloads key actions and press-to-talk settings together by mtime. An active
voice session does not switch state machines mid-course; new settings are applied after this
gesture has fully finished. The device profile and the audio endpoint still require a bridge
restart. If a new file cannot be parsed, the runtime keeps the last valid configuration.
F5 leak prevention does not depend on the voice-shortcut configuration, and the low-level
hook does not convert F5 into any host shortcut.

Configuration versions follow `config.SCHEMA_VERSION`. Current voice settings only write
press-to-talk shortcuts, per-program memory, and their default/automatic/manual sources; old
toggle-style voice is not interpreted as press-to-talk. Desktop behavior saves automatic
bridge start and the window-close method separately: a new configuration, a missing value,
or an illegal value defaults to “隐藏到通知区域”; an already legal choice of
“隐藏到通知区域” or “完全退出” is kept as-is. Runtime migration marks are not written back
to the user file; a new configuration is generated only after the user explicitly reselects
and the UI saves automatically.

`remote_selection` uses independent sub-version 1, and only saves the ContainerId SHA-256
digest of added devices, supported profiles, and the registered active key; it does not save
raw identity. An old configuration that is missing this item is not selected automatically.
A device switch does not hot-change the identity of an existing worker: it first confirms
that the old service has exited, then saves atomically and starts according to the original
running state. A failed save rollback blocks start; remove currently only clears the software
record and stops the service, and does not delete the Windows pairing.

The configuration privacy guard recursively rejects fields such as address, device ID, device
path, interface ID, and token, case-insensitively. Diagnostic capture also does not provide
an “include device path” switch.

## 11. Settings UI and diagnostics

`qt_settings_app.py` exposes the Python model/controller to QML. The main pages are:

- `DevicePage.qml`: device, key reception, remote service, runtime log, updates, and desktop
  behavior;
- `ButtonsPage.qml`: a top application bar (“全局” plus each application profile plus an
  “新增应用” button); a click switches the currently effective profile and checks the
  effective item. The body is a visual hot-spot map of the remote photo; pressing a real key
  highlights the corresponding hot spot and focuses the left and right cards on that key's
  single-click/double-click/long-press primary/secondary actions. The bottom bar
  “整体配置” handles export/import of the global keys and all application profiles. The
  mapping is saved automatically after editing;
- `VoicePage.qml`: voice-input mode (mode 1 remote microphone / mode 2 local microphone),
  local-microphone device selection and refresh, output endpoint, voice programs, per-program
  shortcuts, actual-speech verification, and the “配置档案” section (apply this
  configuration / update / rename / duplicate / delete confirmation / export one item, and
  at the bottom save current as a configuration, export all, and import a configuration);
- `main.qml` / `Tokens.qml`: the window, three-page navigation, and design tokens.

The settings window uses a fixed global frame: the top keeps the product identity and the
three-page navigation, the middle page scrolls independently, and the bottom shows only one
ordinary status or error from `SettingsController`. Ordinary status uses a neutral color;
it does not color or word “进程已启动” as “RC003 已连接”. An error takes priority over
ordinary status, and a later successful operation clears the old error. Settings are saved
automatically by responsibility; “启动服务” on the device page uses only the last already
saved settings, and does not also submit unfinished edits from other pages.

There is no longer a separate permissions page or diagnostics page. Bluetooth, key reception,
the HID helper, VB-CABLE, the output endpoint, and voice-program status return to the
corresponding business rows. Items that need a human judgment are explicitly marked as
manual verification, and a unified true/false authorization state is not synthesized.
Automatic rechecks do not actively play a test sound; the sound-channel test is started only
when the user clicks.

Time-consuming WinRT, PortAudio, and system diagnostics run on a background thread. Window
exit stops hotkey capture, real-key detection, the diagnostic worker, and leftover audio
preflight streams in order; a failure in one step does not skip later cleanup.

### 11.1 Manual-update boundary

> The following records the update and distribution design from the upstream phase. ButtonPoint removed the in-app update, rescue install, and official installer-download entries when 0.2.8 was integrated. For the current private-runtime and packaging boundary, see [ButtonPoint private runtime and mouse control](../../../docs/guides/private-mouse-control.md).

The official source of software updates is `application_update.py`. Only after the user
clicks “检查更新” does the settings controller, in a background worker, access the fixed
`HZDavy/MoteDeck` GitHub Releases. Startup, background running, and timers do not trigger
network access, and the client does not store GitHub credentials. A Release tag is only a
release number; version comparison strictly reads the internal version carried in the
installer or portable ZIP file name in the same Release. If the assets, `SHA256SUMS.txt`,
prerelease state, or versions cannot corroborate one another, that Release is unusable.
Current releases are primarily Inno Setup installers (`MoteDeckSetup-<版本>-unsigned.exe`);
a Release that only provides an installer is equally usable. The portable ZIP is still kept
as a compatibility format. New tags match VERSION; the naming rules are in
`VALIDATION-AND-DELIVERY.md`, and historical tags and asset formats remain compatible.

API requests are allowed only to `api.github.com`; an asset's initial URL must belong to a
`github.com` Release of this repository, and redirects are allowed only to GitHub asset
domains. Response size and asset size both have caps, and a single network wait has a
timeout. A portable build or a source run selects the ZIP; an old installed build also
selects the ZIP when the Release has no installer, and keeps the old choice only when a
historical Release has an installer. Downloads are written to
`%LOCALAPPDATA%\RemoteMic\RC003\updates\<版本号>\<文件名>.part`, and API size,
`SHA256SUMS.txt`, and the SHA-256 digest when GitHub provides one are checked in order; only
after all pass is the file atomically renamed to the official name. Cancel, interrupt,
verification failure, and write failure clean up the temporary file.

The current public version may run as administrator per temporary instructions, so the
update path never executes a downloaded file, and it does not automatically close, overwrite,
or restart the program. The UI only provides “打开文件夹”; both the installer and the
portable ZIP are handled manually by the user after fully exiting the current version.

When a background bridge exists, “检测真实按键” no longer contends for Raw Input/HID tap;
it writes a one-shot local file request, and the bridge swallows the next press/release,
returns the logical button id, and does not execute a mapping. If the bridge mutex state
cannot be confirmed safely, the settings page stops detection and does not guess “not
running.”

The primary mappings of all 13 physical keys are uniformly editable; only the physical
microphone button additionally offers “按住说话”, and other keys only offer ordinary actions
or chords. The Voice page remembers one press-and-hold shortcut set per program, and records
whether the source is default, automatically read, or manually captured. Ordinary automatic
reads do not overwrite a legal manual value; the source switches back to automatic only when
the user actively refreshes successfully. Whether a voice slot is selectable is decided by
`voiceSlotEditable()`: mode 1 only opens Voice 1 (the microphone button); mode 2 opens Voice
1 / Voice 2 and either may be bound to any key. In mode 1, applying an old profile that has
conflicts is rejected as a whole by `voice_conflicts()`, and the user is told to change the
voice actions on those keys first. The microphone key's default mapping is press-to-talk, but
it can be changed to an ordinary action.

Several input sources may try to claim that request at the same time. `key_detection_bridge.py`
must first take an exclusive claim lock with `O_CREAT | O_EXCL`, and only then read and move
the request JSON; if writing the result fails, it tries to restore the request. Reading the
file before contending for the lock can produce a double failure under Windows share timing.

## 12. Threads, queues, and resource ownership

| Owner | Resources | Stop/failure principle |
| --- | --- | --- |
| asyncio main thread | Supervisor, BLE lifecycle, tray-exit coordination | If cleanup fails, stop the reconnect loop |
| BLE worker | CONTROL/AUDIO queues and decode callbacks | Notify the supervisor on exception; do not die silently |
| Audio playback worker | 64-frame PCM FIFO, stop barrier, and blocking PortAudio writes | A full queue, write failure, or barrier timeout stops forwarding and requests reconnect; keep the sink if not yet stopped |
| Raw Input thread | Hidden window, device notifications, key state | On join timeout, keep the listener reference |
| Low-level hook thread | Physical-key state, tagged voice edges, and old direction-ownership compatibility | Report start success only after the message queue is ready; protocol 4 original-key intercept is in the HID host |
| HID tap thread / admin helper | Loopback server, fixed scheduled task, target-process handle, Gadget messages | The helper has no dynamic target parameters; validate the task XML, helper hash, and client PID; heartbeat/size are bounded |
| Tray thread | Win32 window, icon, menu | Post exit back to asyncio; do not touch BLE directly |
| Qt diagnostic thread | One diagnostic task | Window exit sends stop and waits in a bound way |
| Qt input operation / `ProcessCapture` | Hidden child process for one shortcut capture, inherited pipes, and a reader thread | The child does not register Raw Input; result, cancel, or parent exit close the input pipe, with timed reaping; after a start is cancelled, a late result is not delivered; keep the owner if stop is not complete |
| Qt update worker | One user-triggered check or download | Send cancel when the process is destroyed; settle the result before a reversible-exit failure, and drop a late result after true destruction; do not execute a downloaded file |
| PortAudio sink | Native output stream | If close is not confirmed, keep the owner and retry |

The most important overall principle is “a reference represents ownership.” While a thread
is still alive, a handle is not closed, a stream is not closed, or a key-up is not confirmed,
an object reference must not be cleared to `None`. Cleanup tries every independent step and
aggregates failures at the end; it must not skip other resources because one step reported
an error, and it must not start a new-generation connection while old resources are still
alive.

## 13. Logging and privacy

On 2026-10-12 the two shortcut-capture pages share `HotkeyCapture(isolated=True)`. The
original key-state machine runs in a one-shot hidden child process, so that Windows on this
machine does not skip the first low-level hook dispatch when the foreground process also
registers keyboard Raw Input; the Qt fallback is still kept. The child returns one combination
and an exit summary through an anonymous inherited pipe. There is no settings window,
configuration write, device connection, or elevation. The frozen program starts through the
same EXE's private `--capture-hotkey-worker` entry, ahead of the desktop-ownership check.
Source runs use the current interpreter's `_base_executable` and the current module root
directly, so that a Windows venv launcher does not indirectly hold the real hook. When
running windowed, standard pipes are restored from inherited handles; only the blocking
reader thread closes stdin, so waiting on a CRT descriptor closed across threads does not
deadlock. Cancel and parent exit notify the child with pipe EOF, and the parent reaps with
a time limit. An abnormal end tells Qt to restore and keeps the original value; late results
from an old round or after a start was cancelled are not written back.

The lower layer keeps the 2026-10-10 `HotkeyCapture` diagnostics: each start allocates an
in-process `capture_id`, accumulates counts at the Python callback entry, on normal return,
and on exception, and keeps the current processing stage plus the stage/type of the first
exception. New diagnostics only update memory inside the callback; the existing event log
and key-handling rules are unchanged. When the low-level implementation is called directly,
start return, thread exit, and start/stop timeouts emit a `diagnostics` summary through the
existing app.log. Settings capture has the parent receive the child exit summary, associates
it with `child_pid`, and records the fixed reasons for a start timeout, an exit before ready,
and an exit during capture. A child's `capture_id` is unique only inside its own process and
must not be treated as a global number across PIDs. Errors enter the original incident report
and ZIP through `hotkey_capture_diagnostics`. The summary also records message wait, message-
loop return, result delivery, and unload results. It does not add a log file, a background
listener, input content, or a configuration field. Having no callbacks is not automatically
treated as a fault; a normal cancel may also be zero. Zero entries only prove that the Python
callback entry did not run; they alone cannot assert that Windows did not dispatch. Exception
text, stacks, native pointers, and key values do not enter the new summary. If a log call
throws, a failure count is kept, and a later writable summary can show that gap. A continuing
disk failure or a force-terminated process may still leave an incomplete record; an exit
summary is not promised to arrive. Verification and the boundary that has not entered the
official package are in `CHECK-HOTKEY-EDIT-001` in `TESTING.md`.

On 2026-10-08 the Xiaomi discovery diagnostics reuse actual query results:
`enumerate_matching_device_paths` and `selected_raw_path` may optionally receive an internal
`diagnostic` dictionary; the original return values and selection rules are unchanged.
`hid_raw_input_lookup` records enumeration/identity-check results; `hid_host_lookup` keeps
the old `reason` and adds `lookup_outcome`, the selected short reference, instance/failure
counts, scan completeness, and the PID resolved this time. Each query keeps at most 3 error
samples, and extra errors are only counted. Only a fixed stage and a Win32 error code or
Configuration Manager CONFIGRET are recorded; the two are not mixed. There are no raw
interface paths, ContainerIDs, registry values, or exception text, and no extra system query
or user action is added. Raw Input enumeration independently holds a user32 declaration with
`use_last_error=True`, so that the native error code from the moment of the call is preserved.

Both kinds of summary write an ordinary log on a result change. Failures enter the existing
most-recent-3-groups fault window as `hid_discovery:*`, and the same record uses `failure_id`
to avoid being triggered twice on the ordinary and detailed paths. When detailed diagnostics
are on, discovery context is kept, so a recent discovery result can still be associated even
if the wait exceeds the pre-sample window; it remains a historical observation with a time,
a process, and the selected short reference. When detailed diagnostics are off, the ordinary
log and its fault summary remain valid; rotation, write failure, and export follow the
existing constraints. A successful interface selection is not the same as a successful
listen, and finding a host PID is not the same as a successful injection. The local and
cross-machine acceptance boundary is in `CHECK-HID-LOG-001` in `TESTING.md`.

On 2026-09-14, element navigation's optional `diagnostic_sink/diagnostic_enabled` is wired
by RC003 into the current writer. Standalone OrthoFocus may omit it; both still share the
navigation source. New records follow the original log switch, asynchronous bounded queue,
rotation, and export, and do not create a new log file or configuration field. When detailed
diagnostics are off, the new foreground-handle data is not collected; start/exit and worker
errors still fall back to ordinary app.log.

`key_received/key_route/key_finished/key_error` only record existing navigation keys, not
character input, and include the current callback's `key_seq`, press/release, the inject
flag, the scan number, the target/foreground handle, navigation state, the branch, and the
original callback return value or exception type/error code. Inside the callback only one
additional scalar read of the foreground handle is added; there is no UIA, window-text, or
process query. `key_seq` is associated with only one hook callback, and does not impersonate
an HID gesture number or an asynchronous move-command number. The target field means this
navigation root window; the foreground handle is stored separately. A return value does not
prove that the target software has responded.

`collection_filter` reuses the actual scan and filter results, and summarizes by
`collection_seq`, window handle, standard control type, and reason. Each collection keeps
at most 128 groups; overflow is merged as `summary_limit`. Types only allow standard UIA
names; an unknown value is written as `UnknownControl`. `visited`, candidate, exclusion, and
depth-limit counts are different stages and must not be added together as a node total; the
total follows `collection.visited` of the same run. Target-attribute exceptions that were
originally swallowed internally additionally keep the first exception type/error code as
`target_read_error`, and do not record the original exception text. UIA properties are not
re-read, and names, AutomationId, chat/input content, screenshots, or control objects are
not recorded. These records only improve investigation; they do not change candidate
filtering, key routing, native-menu passthrough, or exception propagation.

The own-window fix adds `local_input` metadata, recording the navigation VK, the action, the
entry reason (`mapped_action` / `qt_key`), and the enqueue result, and follows the original
diagnostic switch. Window keyboard text is not recorded. Action entry and selection changes
are still confirmed by the original `action` / `move` records; enqueue is not the same as a
successful move.

On 2026-10-02 the click chain adds `command_started/command_discarded`,
`point_probe/point_probe_error`, `mouse_submission/mouse_action`, `semantic_action`, and
`target_skipped`. It records the existing command, selection/target counts, safe-probe counts
and verified coordinates, native request/return counts, the actual last-error, elapsed time,
and the type/available error code of the exception and the direct cause. It does not record
exception text, control text, or objects. When detailed diagnostics are off, these detailed
events are not emitted; `cause_type/cause_code` of original lifecycle errors still fall back
to the existing ordinary log. Normal, partial submission, pre-send exception, and unconfirmed
release are recorded separately. `submitted` only confirms the batch count, and does not
prove the target application's final effect. The semantic fallback records whether a method
returned or was unavailable, and does not impersonate the native stack of the underlying
semantic method. All records follow the current asynchronous writer, rotation, collection-
failure mark, and final ZIP, and do not add a log file, configuration, or manifest version.

On 2026-09-28 the remote-receiver stop diagnostics follow `app.log`, the incident report, and
the existing export whitelist. The fixed source mark of `bridge_control_windows` is recorded
with the stop request. `Client` and the HID worker only record a fixed cleanup stage, state,
elapsed time, and the most recently completed stage. `CleanupProgress` remains readable for
a timeout snapshot when the Python business stack is hidden by Cython. From version 16, the
receive pipe allows a bounded `elapsed_ms` in strictly enumerated diagnostic messages;
concrete packets, user paths, and arbitrary exception text must not enter these logs. After
the OS confirms an abnormal exit, the parent reuses the existing single-threaded, time-limited,
read-only PowerShell collection queue to query Application Error 1000, matches by PID/creation
time and the window, and only projects a safe module basename, version, exception code, and
offset. No event, a query failure, or not finishing before the application ended is recorded
explicitly as unavailable. Neither this metadata nor the thread snapshot equals a native
stack or a root-cause proof. The corresponding item is `CHECK-REMOTE-SHUTDOWN-001`; these
stop diagnostics have entered the `.77` local test ZIP.

On 2026-10-10, source-internal protocol 25 adds a fixed `voice_cleanup` record. Immediate
observation callbacks of `SelectedDevice` are received by two workers onto the existing
`Observation → Channel → Client → app.log`. This covers subscription revocation and native
resource release. Each cleanup has at most 64 ordinary records, the first failure, and two
summaries; omitted counts are recorded explicitly. The summary distinguishes a current-
operation failure from a retained historical failure, and carries the first numeric error
and remaining service/session ownership. Metadata construction or an observation-callback
exception must not skip native release or change the cleanup return value. The client hands
failure records and summaries to the existing incident report under an anonymous run number,
and uses its first/last-failure retention rules so that a window-tail eviction does not lose
a critical error. System-event results and fixed unavailable reasons also use this round's
fault key. New content is only fixed enumerations, numbers, and a necessary module basename;
detection identity is unchanged, and paths, addresses, tokens, exception text, and audio do
not enter the record. The notification API, revocation writes, retries, historical-failure
protection, exit codes, and user operations keep their original contracts. The absence of a
matching system event is still not proof of no fault. This item has entered the `.89` local
test package; the original `.88` ZIP does not contain this change. Evidence and the capability
boundary are in the 2026-10-10 subsection of the same test item.

Pipe version 17 adds `voice_query`, and records live/cached queries, attempt numbers, before
and after connection state, elapsed time, system and protocol errors, and bounded interface
UUIDs, handles, and properties through the existing `app.log` and export entry. Each query
has at most 32 interfaces, chunked 8 per message to obey the original 2048-byte pipe cap.
Totals and offsets are kept; audio, addresses, and arbitrary exception text are not recorded.
Version 17 has entered the `.78` local test ZIP; the existing `.77` ZIP does not include this
capability.

Pipe version 18 adds `voice_link`: at voice-session creation, active, characteristic query,
ready, failure, and the cleanup stage after an open failure, it records restricted
device/service access state, service location, sharing mode, session state, the keep-alive
flag, elapsed time, and system error codes. Unknown is `-1`; it does not read identity text
or request permissions. Query and connection snapshots of each open total at most 16 items,
and follow the existing log and export path. A normal exit has additional fixed cleanup-stage
logs. Direct WinRT notifications are counted by the parsed control/audio category; buffered
replay after negotiation is not counted again. Version 18 has entered the `.79` local test
package; `.78` is still version 17. Ordinary keys and WeType press-to-talk on one model-B
unit have already been tested on hardware; see `CHECK-REMOTE-B-VOICE-SESSION-001`.

Unpackaged source pipe version 20 extends the `hid_startup` added in version 19: the HID
startup thread provides, through an independent queue of at most 128 entries, a fixed stage,
state, elapsed time, allowed exception types/reason types, numeric error codes, the host PID,
a script error line number, and fixed `reason/details`. When the queue is full, the earliest
record is removed and recent records are kept; dequeue may additionally provide 1 lost count.
The worker event loop writes the pipe uniformly and still obeys the 2048-byte per-message
cap. Internal steps cover selected-host lookup, driver read, PDB identity, cache and download,
the symbol API, layout validation, in-process module confirmation, and listen installation.
The worker adds timeouts of the three wait stages and the original exception, and on exit
drains cleanup evidence. `details` has at most 12 items, and only allows numbers, a file
digest, a public PDB build identifier, at most 64 bytes of disk construction code, and a
fixed worker stage. A function location is a file-relative offset; arbitrary runtime memory
is not read. Exception text, device addresses, private paths, and audio do not enter the
record. The startup-thread context is restored on exit, and periodic source checks do not
regenerate internal startup logs. A metadata rejection or a log-callback exception does not
change the attach result; a non-fatal return value from the symbol-cleanup API is recorded
separately. An already failed startup task is not recorded again as a cleanup failure; a
real startup-cleanup failure keeps the failed state and affects the worker exit code.
Environment collection first saves a fixed disk-drive fingerprint and a complete PnP model
fragment, then queries the model/firmware properties Windows provides. A timeout keeps the
last complete snapshot and notes a partial result; a missing property or a PnP REV is not
inferred as a real hardware version. No new BLE connection, device command, or recovery
action is added; see `CHECK-REMOTE-HID-STARTUP-001`.

On 2026-09-13 the original “日志目录” entry on the settings page was changed to “导出日志”.
`log_export` reuses the file names and rotation counts of `logging_setup` and
`diagnostic_trace`, only reads a fixed whitelist, does not recursively collect the log
directory, and does not follow a link/reparse file of an individual log. A single file is at
most 8 MiB, and a bounded snapshot is taken from the already opened file size; an overly long
text keeps recent complete lines. The original logs and write service are unchanged.
`export-info.json` is a derived note inside the ZIP, recording the program version, export
time, and file-read status; it does not contain configuration, recordings, or raw local
paths. While a source file is still being written, a cross-file atomic snapshot is not
promised. The UI reuses the original CompactLink, a standard save dialog confirms the target,
and the default is the desktop with a ZIP name that includes the date and time. The background
task reuses SettingsController's thread registration, exit cancel, and late-result drop; a
repeated click does not start a parallel compression. The temporary ZIP is in the selected
target directory, and after completion the selected file is replaced atomically. On failure
its own temporary file is cleaned up and the original target is kept. Exported files belong
to the user, and are not automatically uploaded or distributed with the program; see
`CHECK-LOG-EXPORT-001`. The existing read-only log-location helper remains for compatibility
calls, and is no longer a UI entry.

On 2026-09-13, generic program context is maintained uniformly by
`voice_interaction_diagnostics_windows`; consumers and acceptance are in
`CHECK-PROGRAM-LOG-001`. The process name is queried live with read-only rights by the
current PID, only the basename is kept, and it is not cached across a PID lifetime. When the
foreground window is unstable before and after, that is marked explicitly. HKL is only the
input locale/layout identifier of that foreground thread, and does not impersonate a specific
TSF profile. It is read with the thread argument of Microsoft's
[GetKeyboardLayout](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getkeyboardlayout);
the existing STA IME-profile observation keeps its own scope.
The diagnostic writer performs the restricted foreground timeline; such timed queries are
not executed inside an input callback. There is no continuous observation when no user input
triggers it. After voice starts there are at most 30 seconds, and after it ends another at
most 10 seconds of observation; ordinary mapping is 2 seconds, sampled every 250 ms and
emitted on change. A window shorter than the sampling period is not guaranteed to be
captured.

`input_environment_diagnostics_windows` is a read-only collection source shared by both
diagnostic writers, and does not participate in key sending or voice runtime decisions.
Through QUERY_LIMITED_INFORMATION / TOKEN_QUERY it reads the elevation state, integrity RID,
UIAccess, session, and creation time of the observer, the foreground PID, and known voice-
process-name candidates. It refreshes on a foreground-identity change or a 5-second interval,
and marks the sample time; a cache must not be treated as a live value. Candidate names reuse
the original provider list of `voice_program_manager`, at most 32 items, and are checked
against the live basename. A name mismatch, a permission denial, and an enumeration failure
each remain unknown; a same-name candidate is not passed off as a service that has passed
module verification. Query results are read according to Microsoft
[GetTokenInformation](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-gettokeninformation),
and higher rights are not requested. An integrity SID first validates buffer bounds, and
only the leaf RID is output. The clipboard only calls
[GetClipboardSequenceNumber](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getclipboardsequencenumber);
it does not open the clipboard or read text. A zero value is unavailable; a sequence-number
change does not mean a particular IME copied or already committed text to the screen.
`input_context_observation` is associated with attempt/provider, and distinguishes
observation during voice from observation after it ends. After a long recording exceeds the
start observation window, the after-end window is still kept, and a concurrent ordinary
mapping does not overwrite it. Foreground/process/clipboard queries of the independent
receive entry also run in the writer; the hook thread only forwards and queues. That machine's
receive evidence is still obtained only when the tool is run explicitly on the controlled
machine. Acceptance is in `CHECK-SUBMISSION-LOG-001`.

`shortcut_observation_windows` is an explicit diagnostic entry, not a second key backend.
The independent process is dispatched by `__main__` before normal startup. There is a
whitelist of specified keys and modifiers, a maximum of 120 seconds, and a cap of 2000
events, an absolute new output path, and asynchronous disk writes. Every key continues to
be passed through according to the
[LowLevelKeyboardProc](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/legacy/ms644985%28v%3Dvs.85%29)
contract. The hook is uninstalled on exit, and the service is not started, nor are the
send/activate-IME entries called. Source and target responses remain unknown; an inject mark
is not identity proof of UU or of another process. The output is deletable local derived
evidence, with no network transfer, and it does not participate in configuration or runtime
decisions. Facts from the capture side and the controlling side must not be passed off as
each other.

On 2026-09-13, a supplement: diagnostic facts are still written asynchronously and uniformly
by `diagnostic_trace`. When the existing diagnostic switch is on, `logs/diagnostic-report.json`
is deletable local derived evidence that is not used for runtime decisions, schema 1, at most
1 MiB / the most recent 3 faults, composed of at most 96 preceding events and 10 seconds of
following events, at most 192 entries each time, with same-session faults merged within 30
seconds and trimmed when necessary. It does not collect audio, input text, titles, or raw
device paths; it only saves existing safe events and state, and cannot guarantee that every
unknown fault produces a report or a direct root cause. The writer uses temporary-file
replacement; a failure does not change device/key behavior. After the switch is turned off,
existing files are kept.

The host-diagnostics extension does not change protocol 4, source revision 1, or takeover
rules. The script-build identifier in ready is the script SHA-256 before the identifier
placeholder is filled, distinct from the final complete script-file digest; the two are used
for running-identity and on-disk-identity verification respectively. Not self-reporting is
unknown, and does not change the handshake rejection conditions. Source-failure evidence only
reads the registry-handle hierarchy of already verified objects and the identity of their Enum
instance root; it does not change the registry or close handles the host holds. When
diagnostics are enabled, at most 8 sources are queried once per round, and the comparison
result is not used as a basis for device takeover. Key names are read with the length defined
by Microsoft
[KEY_NAME_INFORMATION](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntddk/ns-ntddk-_key_name_information),
and user mode queries according to the
[NtQueryKey convention](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/wdm/nf-wdm-zwquerykey).
Names are classified only in memory; logs only keep a fixed classification, a status code,
and a short digest reference.

Voice-edge confirmation is associated with the existing attempt, and distinguishes hook not
established, native send exception, local hook-confirmation timeout, and success. The
foreground process/thread is only used to judge focus association. A successful confirmation
is still not the same as the voice program opening the microphone, audio arriving, or correct
commit to the screen. Device-registration digests and profile metadata may be carried into
later device adapters; the actual support scope of the current low-level implementation is
not enlarged by that.

The main runtime log is `%LOCALAPPDATA%\RemoteMic\RC003\logs\app.log`, rotated at 512 KiB
with 1 backup kept. The final result of installing/removing the administrator key component
is sanitized by the ordinary main process, written once to `logs\hid-helper.log`, and closed
immediately, rotated at 512 KiB with 1 backup kept. The elevated helper does not write a
user-controllable path. Detailed traces rotate at 512 KiB / 1 backup; on export each log is
read at most for the last 512 KiB, and an incident report is still at most 1 MiB. The 2nd and
3rd backups of an older main log and detailed trace can still be exported at 512 KiB each,
and are discarded only after the corresponding writer rotates successfully the next time.
If rotation or deletion fails, the backup is kept for export and retried on a later rotation.
Only ordinary files with fixed numbers are cleaned; reparse points, directories, and unknown
files are skipped. Export itself does not delete source logs, and a ZIP the user saved does
not participate in automatic cleanup. Logs may record:

- Fixed state names and exception types;
- Logical button names and voice modes;
- Statistics such as PCM frame count, duration, and peak;
- Candidate counts, boolean matches, and exit codes.

Logs must not record:

- Bluetooth addresses;
- WinRT device ids, or HID/device interface paths;
- Device tokens, or raw handles/addresses;
- User voice content or recognized text;
- Machine-local paths that may be carried in a native exception.

The persistent log handler removes the traceback, and replaces an exception passed as a log
argument with the exception type. This is only a second line of defense; call sites must
still use fixed messages and privacy-safe fields.

## 14. Build, install, and third-party assets

`build/RemoteMicRC003.spec` produces a one-dir, windowed, unsigned PyInstaller candidate.
The finished root directory only exposes the unelevated desktop EXE. The self-contained,
ordinary-manifest, narrow-duty HID helper is kept inside `_internal` and is not shown as a
user entry. The helper is packed only with the fixed task lifecycle, WUDFHost
verification/injection code, the fixed Gadget asset, and restricted reading of the selection
digest. It reuses the official path of the configuration module, reads only the selection
fields of the original JSON, and does not call configuration normalization. The build excludes
Qt, BLE, audio, diagnostic scanning, and voice-settings dependencies. The desktop build also
includes QML, device profiles, remote photos, and already verified optional assets.

The gate order of `build/build-candidate.ps1` is:

1. Prepare the virtual environment and fixed dependencies;
2. Public-boundary scan;
3. Download and verify the fixed VB-CABLE package;
4. Download and verify the fixed Frida Gadget;
5. Run the full tests with a `ResourceWarning` gate;
6. PyInstaller build, and confirm that the root directory has only the main EXE and that
   the HID helper exists in the internal directory;
7. Frozen-EXE `--dry-run` and Qt runtime checks.

Frida Gadget and VB-CABLE are both fixed download and hash gates of a candidate build. The
PyInstaller spec verifies Frida again and places it into the desktop directory and the
self-contained HID helper separately. Missing files, a hash mismatch, or a helper that was
not generated all stop the build immediately; a package that does not have complete HID
capability must not be produced while still carrying forward candidate conclusions.

The historical installer source `installer/RemoteMicRC003Setup.iss` is a per-user install and
no longer enters new release packaging; it does not auto-start or automatically install
drivers. After files are written, it only starts the fixed `--install-task` of the HID helper
in `_internal` through a Windows administrator confirmation. If the user refuses UAC, the
main program can still be installed, but all custom key mappings are disabled, only original
Windows key operations are kept, and “修复权限” is provided. Before upgrade and uninstall,
`stop-app.ps1` is called, and it only handles a `RemoteMicRC003.exe` under the install
directory whose full path, PID, and CreationDate all match. A version that supports the
full-exit contract only accepts an atomic request and waits for normal cleanup; a refusal or
timeout stops the install, and there is never a force-kill. A published old two-process
version first stops the bridge normally through the old tray control window, and validates
the PID that owns the window, then brings the remaining settings shell to the foreground and
waits for the user to save or discard edits and fully exit. The installer does not force-kill
the settings shell. Only when rights are clearly insufficient does it retry once after
administrator confirmation. If the control entry is missing or identity cannot be confirmed,
it stops immediately and does not raise a meaningless UAC. Only after all processes are
confirmed ended does an upgrade delete and rewrite the pure program directory
`{app}\_internal`, and delete a same-named HID helper that an old version once left in the
root directory; it does not delete configuration, logs, or capture data in LocalAppData.
Before deleting program files, uninstall uses the fixed `--uninstall-task` to delete the
scheduled task and the Program Files helper. A cancelled UAC or a cleanup failure aborts
uninstall, so that a task pointing at a dead file is not left behind.

The Frida Gadget and VB-CABLE packages both use a fixed URL/version/SHA-256. Runtime still
verifies again, and does not treat “a successful download at build time” as permanently
trusted.

## 15. Verification layers and current facts

| Layer | What it can prove | What it cannot prove |
| --- | --- | --- |
| unittest | State machines, exception paths, resource ownership, privacy/build contracts | Real Bluetooth, drivers, or IME behavior |
| Windows API smoke | ctypes ABI, Raw Input/SendInput/tray lifecycle | Every RC003 usage, and long-term stability |
| QML off-screen load | QML can be created, key layout contracts, window lifecycle | Every combination of GPU/scaling/theme on a user's machine |
| Frozen EXE smoke | PyInstaller dependencies are complete, and the entry can run | BLE/audio/privilege success on real hardware |
| Real-hardware acceptance | Key and voice facts of the current candidate on a specified machine | Other machines, sleep, long running, or security-software compatibility |

On 2026-09-04 the current source completed 1920 full unittests, with 7 skipped by platform
or safety conditions. The test log had no `ResourceWarning`, and no unclosed event loop or
socket. `compileall`, source `--dry-run`, a public-boundary scan of 508 files, `pip check`,
and `git diff --check` all passed. This batch had no build, package, or release, so these
results prove the automated baseline of the current source, and do not prove that the frozen
EXE, the installer, the scheduled task, or the hardware path has already passed. Detailed
historical review commands and evidence are in the
2026-08-21 full code review;
later batches are in `MAINTENANCE.md`.

The 2026-10-20 dual-voice-mode and configuration-profile batch: a local `unittest discover`
full run of 3378 items passed, with 10 skipped by environment conditions, in 485.835 seconds.
There are targeted cases for mode 1's short-press guard, mode 2's local capture forwarding,
profile voice fields and conflict rejection, and `export_library()` library format and data-
directory protection. The element-navigation module had 269 items pass, covering the
`ignore_dirty`/`max_age` fast path and the existing diagnostic contract. These results only
prove an automated baseline; they do not prove a real remote microphone, real local-microphone
quality, the floating-window feel of a real Chromium application, or frozen-EXE behavior.
Hardware acceptance items are in the corresponding batch in `TESTING.md`.

The 2026-10-20 mode-1 short-press-guard full-path and Voice-page tidy-up batch: after
compilation through the only official entry `build/build-candidate.ps1`, 3383 items passed,
11 were skipped by environment conditions, in 478.646 seconds, and 88 business native modules
plus internal-archive verification of both EXEs passed. Five new regression cases cover
short-press zero-injection on the three paths of ATVV `MicButtonPressed`, a first trigger
that precedes with `AudioStarted`, and `AudioStopped`, and confirm that driver-level
(Interception) short-press `backend_for` was never called. The intercept is before
`_voice_shortcut.apply`, so it is independent of the injection backend. The Voice page's
configuration profiles were moved into `SettingsDialog`, and after `localMicrophoneRow`
dropped the status/action placeholder columns it no longer covers the explanation text.
These results only prove an automated baseline; they do not prove whether a real remote
short press will be ignored by a third-party IME, and they do not prove dialog scrolling
feel at the minimum window size. Hardware acceptance items are in 「重打 7」 of `TESTING.md`.

The 2026-10-20 mode-1 voice-key-pops-on-press batch: the 0.55-second short-press guard and
all of its call sites and test doubles were removed. The three paths—HID physical edge, ATVV
`MicButtonPressed`, and `AudioStarted` as the first trigger—all inject key-down at the
instant of press, and physical release or `AudioStopped` immediately supplies key-up. Mode
1's two release paths force `LATCH` to `CLOSE`, and a short press is no longer latched, so
the UI does not keep showing recording after the device stream has already stopped. After
compilation through the only official entry `build/build-candidate.ps1`, 3382 items passed,
11 were skipped by environment conditions, in 463.599 seconds, and 88 business native modules
plus internal-archive verification of both EXEs passed. The 8 `VoiceRemoteMicrophoneModeTests`
items cover immediate injection on the three trigger paths, `AudioStarted` deduplication, and
the driver-level `backend_for` call at press. The cost is that a short press makes the IME
receive a very short press (the user has confirmed this is acceptable). These results only
prove an automated baseline; hardware feel and the IME's actual pop-up timing are in
「重打 8」 of `TESTING.md`.

As of 2026-08-30, historical cross-machine results have already proved: a unique usable RC003
can be selected among multiple candidates, all ordinary keys can be recognized on the mapping
page, Notepad mappings work, press-and-hold voice yields non-zero PCM and recognized text,
and F5 no longer leaks a date/time into an input box. The On-request hardware probe ultimately
did not receive `START_SEARCH`, and toggle-style has been formally withdrawn. The latest code
checkpoint still needs a retest of directional single-trigger and long-press, HID-loss release
completion, a repeated start only bringing up the old window, old-bridge upgrade migration,
re-logon autostart without UAC, preauthorized helper repair/uninstall, and HOLD short-stream
tail, disconnect/reconnect, sleep resume, long running, privileges, and security-software
compatibility.

## 16. Module index

| Area | Main files |
| --- | --- |
| Entry and assembly | `launcher.py`, `__main__.py`, `app.py` |
| Connection supervision | `connection_supervisor.py`, `single_instance.py` |
| BLE/ATVV | `ble_transport_winrt.py`, `atvv_protocol.py`, `atvv_session.py` |
| Audio | `audio_output.py`, `audio_playback.py`, `audio_playback_worker.py` |
| Ordinary keys | `raw_input_windows.py`, `hid_identity.py`, `button_gesture.py` |
| Action output | `key_mapping.py`, `win32_input.py`, `action_executor.py` |
| F5 / cross-source voice arbitration | `app.py`, `hotkey_capture_windows.py`, `voice_key_physicalizer_windows.py` |
| HID tap and preauthorized helper | `frida_compat.py`, `frida_hid_tap_runtime.py`, `frida_hid_tap_injector.py`, `hid_elevation_windows.py`, `hid_helper_launcher.py` |
| Doubao compatibility | `doubao_rpc.py` |
| Configuration/IPC | `config.py`, `key_detection_bridge.py`, `key_testing.py` |
| Settings UI | `qt_settings_app.py`, `settings_ui.py`, `qml/*.qml` |
| Settings shortcut capture | `hotkey_capture_windows.py` original state machine, `hotkey_capture_process.py` short-lived process and pipe; held uniformly by the settings controller |
| Manual update (upstream history) | `application_update.py`, `qt_settings_app.py`, `qml/DevicePage.qml`, `qml/main.qml` |
| Diagnostics/logs | `windows_diagnostics.py`, `logging_setup.py`, top-level diagnostic scripts; the historical On-request probe has been withdrawn |
| Resources/device catalog | `resources.py`, `device_catalog.py`, `device-profiles/` |
| Driver help | `vb_cable_bundle.py` |
| Build and install | `build/`, `installer/`, Windows CI workflow |

## 17. Documentation entries

| What you want to know | Authoritative entry |
| --- | --- |
| Current entry points and platform structure | [Architecture overview](../../../docs/development/architecture.md) and [feature modules](../../../docs/development/modules/README.md) |
| Install, configuration, run, test, and build commands | `README.md` |
| Upstream attribution, licenses, and third-party boundaries | `ATTRIBUTION.md`, and the license files at the repository root |
| Current test methods and manual acceptance items | `TESTING.md` |
| Performance baseline, real performance issues, and the optimization path | `PERFORMANCE.md` |
| Symptoms, causes, and fixes of a single known fault | `bugs/BUG-*.md` |
| Maintenance batches, source baselines, and verification evidence | `MAINTENANCE.md` |
| User-visible version changes | `CHANGELOG.md` |
| Scope and conclusions of one full code review | `reviews/` |
| Feature exploration and process discussion not yet implemented | `discussions/` |

For a first handover, the suggested reading order is this document, `README.md`, and
`TESTING.md`, then the corresponding `bugs/`, maintenance records, or review reports for the
current task. There is no need to read through every historical work log first.

## 18. Ledger maintenance rules

- A new change must first determine the resource owner and the retry boundary after failure.
- An input path must not perform potentially blocking PortAudio, disk, or process operations
  on a callback/hook thread.
- Control events must not share, with discardable audio, a queue that audio can fill.
- `AUDIO_STOP` must not pass audio of the same generation that the application has already
  received; cross-queue handling must keep ordering evidence.
- Host shortcuts and device `MIC_OPEN/MIC_CLOSE` must be delivered in the established order.
- Automated checks, frozen smoke, and hardware acceptance must be written separately, and
  must not be passed off as one another.
- A candidate's source commit, directory EXE hash, ZIP hash, and in-ZIP EXE recheck are
  written into the maintenance/release record. This document only states that artifact-
  identity rule, and does not repeat the specific values of each package.
- Do not commit binaries, device identity, personal paths, credentials, or voice content.
- External distribution must continue to meet the GPL-3.0-only source-provision and
  third-party notice obligations.
- Update this document only when the project goals, user workflow, module responsibilities,
  key data chains, official boundaries, or long-lived conclusions change. Details of a single
  fix first enter a fault, maintenance, or review record.
