# ButtonPoint Windows changelog

The current ButtonPoint source version is in [VERSION](src/motedeck/VERSION). Subsequent incrementing and the public-release boundary are described in the [versioning rules](../../../CONTRIBUTING.md#versioning).

## ButtonPoint 0.8.123 — WeType inactive capture-route guidance

- Detect when Windows `AudioPolicyConfig` rejects all running WeType helper processes with `HRESULT 0x80070057` while `wetype_update.exe` is absent (indicating WeType is not the active input method), raising `ImeCaptureSessionInactiveError` (`wetype_ime_inactive`) and logging actionable recovery guidance while preserving fail-closed `voice_route_unavailable` handling.
- Document the active-IME prerequisite (`wetype_update.exe`) across the first-use, FAQ, RC003, and bilingual README guides, and record the completed Notepad/Edge real-editor acceptance ([#7](https://github.com/cherwinyu/ButtonPoint/issues/7)).

## ButtonPoint 0.8.122 — Windows source shortcuts

- Create a ButtonPoint desktop or Start menu shortcut from a Windows source checkout. Both open Settings directly with the checkout's Python environment. The script refuses to overwrite a shortcut that points elsewhere.

## ButtonPoint 0.8.121 — Bluetooth connection guidance

- Android 0.2.30 directs you to Quick Settings if the app cannot use Bluetooth. On some phones the Bluetooth switch in Settings stays on while connections are restricted. The app leaves the phone’s Bluetooth settings and pairing unchanged.

## ButtonPoint 0.8.120 — retry instructions when returning to the phone

- Android 0.2.29 shows a refusal received while the control page was paused or in the background. Returning to the same page does not start a connection. A cancelled request leaves no retry notice.

## ButtonPoint 0.8.119 — retry instructions after screen rotation

- Android 0.2.28 keeps the connection error visible when the screen rotates. Retrying or choosing another computer clears the previous instructions.

## ButtonPoint 0.8.118 — retry after cancelling a phone connection

- Android 0.2.27 starts a fresh handshake when you cancel an unfinished request and immediately retry on the same computer. The retry gets its own timeout. An established standby connection stays available.

## ButtonPoint 0.8.117 — keep the reason for a refused phone connection

- Android 0.2.26 keeps the retry instructions visible when a refused Bluetooth connection closes before the connection worker finishes. A late close cannot retire a newer attempt to the same computer.
- The pointing stick and touchpad now report their disabled state to accessibility services when input is unavailable.

## ButtonPoint 0.8.116 — controls in short landscape windows

- Android 0.2.25 puts the connection controls and the active page side by side in short landscape windows. The direction pad and touchpad stay usable when a connection notice appears at large font sizes.
- Windows tests now control the repeat timer for a simulated tap and isolate unrelated mouse status writes in the settings recovery probe. The probe still runs the worker and checks shutdown within its original deadline.

## ButtonPoint 0.8.115 — readable connection notices

- Android 0.2.24 keeps the next step visible when a control connection fails. The English and Chinese notices are checked at double font size in portrait and landscape.

## ButtonPoint 0.8.114 — phone authorization and reconnects

- Pausing or revoking a phone closes its old control sessions immediately, even if the phone has stopped sending heartbeats. Other phones stay connected.
- The receiver drops incomplete handshakes after eight seconds and waits briefly before retrying a failed Bluetooth listener.
- A new Android and Windows loopback test covers first contact, approval, reconnect, one input, pause, resume and revocation.

## ButtonPoint 0.8.113 — receiver cleanup

- The idle listener releases its last session and socket without waiting for another phone. A replacement connection discards the old pending ready message.
- A full send queue now releases the stalled connection and its control slot. Other phones receive one updated snapshot.

## ButtonPoint 0.8.106–0.8.112 — development changes

- With a live invitation, a paired phone can request access from the normal connection screen. Approve it on the PC and reconnect from the phone. Approval never activates the rejected connection.
- Android 0.2.23 distinguishes missing authorization, full connections and incompatible control versions. A cancelled or superseded request cannot display its reason on a later attempt.
- The PC retires closed control sessions, discards frames returned after shutdown and avoids sending a pending denial through a closed connection.
- Improved recovery after interrupted shortcut writes and retained exit diagnostics. An installer without a reviewed predecessor list supports a clean first install only. Hardware acceptance and production signing remain separate.

## ButtonPoint 0.8.105 — source update

- Added bilingual onboarding, current UI screenshots and an installation guide.
- Assigned distinct Windows and Android CI check names and updated the field acceptance handoff.
- Check the public release page for distribution status. Existing application identities and voice limitations continue to apply.

## Historical version records

Upstream candidate numbers, tags and attachment names follow the MoteDeck conventions described here. During the candidate phase, a continuously incrementing `candidate.N` test sequence was used.

Official releases place the finally adopted candidate number in the last version digit: adopting `candidate.30` was published as `v1.0.30`,
and later candidates continued incrementing from `candidate.31`. Official tags do not include `windows`, `rc003`, or `candidate`.
Official release attachments are the unsigned installer `MoteDeckSetup-<version>-unsigned.exe`, `SHA256SUMS.txt`,
and the fixed filename `MoteDeck2Vokie.zip`. The complete naming rules follow
the "Version and naming rules" section of `VALIDATION-AND-DELIVERY.md`.

## ButtonPoint December 11 development candidate

- Integrated the WeType capture-route restoration changes and isolated v2 recording requests, Android connection ownership and incoming frame parsing.
- Added Android multi-computer selection and target-side offers. The Windows receiver can manage new admission and stop the current v2 generation.
- Added temporary configuration migration recovery, sparse application profiles and selected upstream Chromecast and physical keyboard updates.
- The private candidate remains experimental pending external IME completion, full candidate acceptance, device tests and same-source artifacts. [Connection and acceptance](../../../docs/guides/android-bluetooth-control.md)

## ButtonPoint 0.8.6 — source record

- Tightened the Android phone-control motion and frame-length contracts to the published wire protocol, and made the RFCOMM server UUID a single shared constant.
- Included unexpected-exit desktop-run markers in log export, skipped Linux backend tests cleanly when evdev is missing, updated packaging license metadata plus egg-info ignore rules, and raised the HID helper generation after the scheduled-task description changed.
- Corrected English UI translations, export warnings, plugin and receipt copy, diagnostic environment names, and documentation that had drifted from the 0.8.5 source.
- This is a source record from the full audit of `e31b77eb`. It is not a signed installer or a freeze-acceptance release. Skin freeze and public-release gates remain blocked. Historical non-noreply commit emails were not rewritten.

## ButtonPoint 0.8.5 — source record

- Records the current Windows source version `0.8.5` at `e31b77eb`. Intermediate 0.7.x and 0.8.x headings were not written in this file at the time; this entry does not invent a feature list for those batches.

## ButtonPoint 0.6.13 — source record

- Restored the Windows phone Bluetooth management entry and kept its skin in sync with the main window.
- Deferred system light/dark appearance changes until the active input is released.
- Kept the isolated test session's language and appearance preferences in its own profile.

## ButtonPoint 0.4.25 — source record

- Tidied the documentation boundaries between the private edition and upstream for configuration, installation, and logs; added the voice-mode and WeType continuation prerequisites; and corrected the development and history entry points. This entry records a source change; no release artifact was produced.

## ButtonPoint 0.4.24 — source record

- Updated the HID helper generation and source fingerprint. Corresponding commit `3d4306b`.

## ButtonPoint 0.4.23 — source record

- Updated the Windows private data paths and documentation navigation assertions. Corresponding commit `b18569e`.

## ButtonPoint 0.4.22 — source record

- On Windows, subscribed to connection events for the selected RC003 to drive voice-connection recovery for the remote. Manual reconnect is retained when connection notifications are unavailable. Corresponding commit `bf1fda9`. Live recovery still needs on-site verification.

## ButtonPoint 0.4.21 — source record

- Added WeType long-voice continuation, off by default, with local enablement, controlled retransmission, and in-order delivery.
- Persisted the local enablement state and added diagnostics from the start of WeType voice through confirmed playback. Corresponding commits `76139d4` through `14dd140`.

## ButtonPoint 0.4.20 — 2026-11-22

- The 「关于」 page uses a high-contrast ButtonPoint silhouette under the dark theme.
- Updated the HID helper generation, completed playback-restore thread cleanup in the voice tests, and corrected brand-copy assertions in three startup prompts.

## ButtonPoint 0.4.19 — 2026-11-22

- The settings page gained 「隐藏任务栏图标」, keeps the lower-right tray restore entry, and saves the choice; the window handle is retained when toggling, and the setting continues to be honored after the window is restored and after theme changes.
- Existing behavior is unchanged for hiding to the tray or fully exiting after the window is closed.

## ButtonPoint 0.4.18 — 2026-11-22

- Removed the upstream icon-selection dialog, related artwork, and switching logic. The sidebar, window, taskbar, tray, and About page now always use the ButtonPoint mark; an old icon setting cannot re-enable the upstream icon.
- Project and help entry points now go to the ButtonPoint repository. Upstream product copy was cleaned from the running UI, while source attribution, licenses, and the existing isolation protections were kept.

## ButtonPoint 0.4.17 — 2026-11-22

- On key cards and the edit panel, the interval status changed from 「已继承」 to 「默认」, matching the wording of the 「使用默认」 action. Functional logic and styling are unchanged.

## ButtonPoint 0.4.16 — 2026-11-22

- On key cards and the edit panel, the interval action changed from 「恢复继承」 to 「使用默认」, and the text uses regular weight. Interval fallback logic is unchanged.

## ButtonPoint 0.4.15 — 2026-11-22

- On the device page, the remote service and pointer control now both use switches. The enabled state and the actual connected/running state are shown separately.
- Closing the service still requires confirmation. If the user cancels or stop fails, the actual on state is kept. Reconnect, restart, and authorization entries remain available on errors.

## ButtonPoint 0.4.13 — cloud QA candidate

- After voice output is closed, late PCM frames are no longer accepted, and flush requests that cannot complete are no longer queued.
- Doubao and Chatterfly quick setup show a prompt when driver injection is unavailable, and do not save an incorrect binding.
- Added coverage for the synthesized-audio shutdown race and the voice-app binding matrix. Real Windows/peripheral acceptance is recorded separately.

## ButtonPoint 0.4.9 — 2026-11-21

- Network connectivity is pre-checked before starting WeType voice. When the network is down, a login is required, or connectivity cannot be confirmed in time,
  the reason is shown on screen and this start is paused. When the network is observed to be unstable but still reachable, a prompt is shown and voice continues.
- The WeType voice network prompt is shown on the foreground screen, and remains in voice settings until the next pre-check confirms the network is normal.

## [0.2.3] — 2026-11-09

- Fixed Issue #42: the `target` field of the 「启用应用」 action (the program to launch) is no longer rejected by key-mapping validation as an unknown field. Both in-app per-app settings and adding an app from the upper right now save normally.
- Fixed Issue #36: when app switching hits a stale key occupancy, the record is cleared and retried at most once. Stale-state cleanup for Raw Input and the keyboard hook was tightened so a still-held physical key is not released by mistake, and the lock-order conflict between the recovery path and config reload was eliminated.
- Continued trimming packaged dependencies: removed unused Qt Multimedia, SpatialAudio, StateMachine, WebView, and unused Labs modules; cleared leftover StyleImpl DLLs from disabled styles, QML debug plugins, and unloaded Qt translation resources. Retained Qt.labs.platform (needed by the tray), FluentWinUI3/Fusion/Basic, QtWidgets, SVG, and the software OpenGL fallback.

## [0.2.2] — 2026-11-08 (official release)

- Fixed the 0.2.1 icon coupling: when the service is stopped, only the tray icon turns red. The window title-bar, taskbar, and desktop icons stay fixed and no longer turn red with it.
- Added support for VB-CABLE’s 16-channel output endpoint (`CABLE In 16ch`): diagnostic checks and the local loopback test no longer misclassify it as “not CABLE Input”. It is also labeled 「（推荐）」 in the 「输出端点」 list, and a newly configured remote selects it automatically, because conferencing and calling apps rarely occupy this endpoint.
- When endpoint saving fails, the prompt is now 「若会议或通话软件正在占用该设备，请先退出后重试」, making it easier to troubleshoot along the occupancy path.
- Size optimization: unused Qt runtimes and entry plugins were trimmed at build time (Qt3D/Quick3D/Graphs/Charts/Location/Positioning/RemoteObjects/Scxml/Sensors/TextToSpeech/WebChannel/WebSockets/VirtualKeyboard/Sql/PDF, and others), along with the Imagine/Material/Universal/Windows control styles and their QML. The FluentWinUI3→Fusion→Basic dependency chain, QtWidgets, QtOpenGL, and the software OpenGL fallback libraries were kept.

## [0.2.0] — 2026-11-06 (official release, major version upgrade; repackaged on 2026-11-07)

- **Repackage and apology**: The 0.2.0 installer first published on November 6 had an upgrade defect. Machines upgraded from 0.1.x continued to use the old HID helper that ran as administrator: that old helper could not find the system process that hosted the Xiaomi Remote 2, so keys could still be detected but the key and voice services never started. Running from source was unaffected, so this was not found before the first release. It has now been fixed and rebuilt from source; the installer contents and checksums were all replaced. Users who already downloaded or installed the first 0.2.0 should download this installer and overlay-install once; later upgrades will not need manual handling. We sincerely apologize for the trouble this caused.
- Added the WinUHid virtual-keyboard driver and 「驱动管理」: the keys page can install or uninstall WinUHid or Interception in one step. The two are mutually exclusive (WinUHid is uninstalled before Interception is installed), and both require administrator authorization. WinUHid is marked as the recommended option; it does not take over the physical keyboard, and it also supports sending mouse clicks through the driver. Each key can independently choose how key events are sent. The left side of 「驱动管理」 shows whether a driver is currently installed (「已安装」 is shown if either driver is installed).
- Added a general 「启动应用」 action: any key can select and launch any local program.
- The voice key gained 「TSF 切换」: the specified IME is switched to automatically before the press, for voice tools that only recognize the current IME. This does not need to be turned on if a global trigger can be set in the IME.
- The voice-key list supports drag reordering; the order is the order actually in effect.
- The Back and volume keys no longer need a manual switch or the 「管理员按键组件」 permission prompt; they now take effect by automatic retry at startup.
- Fixed two Xiaomi remote models being misidentified: the device model is now read directly during the scan.
- Fixed a short press being ignored immediately after the previous utterance ended, so the voice mode could not be switched, and an occasional crash of the restart-voice prompt window.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3475 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. HID `--self-check`, and the main program `--dry-run` and `--qt-runtime-check`, all passed. The unsigned installer `MoteDeckSetup-0.2.0-unsigned.exe` (182625816 bytes, SHA-256 `35cb0c23d246a11c8673a333588fdfdea03e64dc5c58073df0dc81ef76bff42d`) was delivered, and the plugin package `MoteDeck2Vokie-0.1.2.zip` was reissued with the package.
- The build manifest added a “do not compile” list: the 7 modules `hid_host_reload_windows`, `frida_hid_tap_injector/runtime`, `gadget_windows`, `frida_compat`, `hid_source_injector`, and `hid_injection_diagnostics` are not Cython-compiled; they go into the package as source and are built into `.pyc` by PyInstaller.

## [0.1.11] — 2026-11-05 (official release)

- Official Google Remote 9450 and Xiaomi Remote 2 Pro are now supported: keys, voice, and 「按键检测」 work on both remotes according to each one’s key layout. Support for Xiaomi Remote 2 is deferred to the next version.
- On the Google remote, pressing the voice key under 「按键检测」 no longer triggers a voice action: previously, pressing the microphone button while detection was on still recorded and sent the voice shortcut as usual; now only the detection result is reported, with no recording, no shortcut, and no voice-mode switch.
- Software profiles (the app bar) share one list between Xiaomi Remote 2 Pro and the Google remote: a profile already present on the other remote can be used directly, and keys the other remote does not have are disabled by default. Each profile’s concrete mappings are still stored separately per model and do not overwrite each other.
- Fixed OpenMexia app entries remaining on the app bar after disconnect: the full per-model library is cleared on disconnect, and leftovers are also cleared when the plugin exits abnormally or when automatic reconnect fails at startup.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3454 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. HID `--self-check`, and the main program `--dry-run` and `--qt-runtime-check`, all passed. The unsigned installer `MoteDeckSetup-0.1.11-unsigned.exe` (182926206 bytes, SHA-256 `18c72a72524a7476e07c63ceb2eb43e371e73c824dbb5712b9e79dbb7e194e32`) was delivered, and the plugin package `MoteDeck2Vokie-0.1.2.zip` (20173 bytes, SHA-256 `d89d1e80d492a4dcf9ee4945dfe703d7269232d36154de91f8807f00988a92cf`) was reissued with the package.

## [0.1.8] — 2026-11-01 (official release)

- Fixed the installed edition reporting 「后台服务当前没有可用的按键通道」 on the keys page after connecting a Google Chromecast remote, with restarting the service also having no effect: the elevated receiver process exited immediately at startup (`exit_code=2`), the parent waited on its named pipe until the 10-second timeout (`pipe_connect_cancelled`), and the key channel therefore stayed unavailable. The root cause was that the frozen entry did not dispatch `--chromecast-worker`, so the argument fell through to parameter validation, was treated as unknown, and caused an immediate exit; the parent had already launched the child with that argument, but the child did not recognize it. A dispatch branch consistent with other worker processes such as timed recording and hotkey capture was added. If that marker is not in the first position, the process still exits 2 as before.
- Paths for the Xiaomi remote, voice, and key mapping are unaffected. The `hid_helper_install_failed` log is a separate failure of the local HID elevation helper scheduled-task install and is unrelated to this fix; after the fix it is still retried and recorded under the original logic.
- Key hot zones on the keys page were remeasured against the bundled high-resolution photos of the physical remotes (separate Xiaomi and Google sets). The left and right key columns are mirrored about the body centerline, and the marks land on the printed labels.
- The installer’s elevation check was relaxed to “block only cross-account cases”: when the installer is started as administrator, the elevated account is first compared with the account logged into the console session (that is, the current desktop). The same account is allowed through with no prompt; only when the elevated account and the desktop login account are not the same person, or the desktop account cannot be read, is the user asked to go back to a normal double-click. The uninstaller no longer performs an elevation check and always allows the operation: when UAC is off or the built-in Administrator is used to sign in, the process is already in an elevated context, and continuing to block would let users install but not uninstall.
- The `MoteDeck2Vokie` plugin content is the same as 0.1.2; this release reissues the same plugin asset with the package.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3454 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. HID `--self-check`, and the main program `--dry-run` and `--qt-runtime-check`, all passed. The unsigned installer `MoteDeckSetup-0.1.8-unsigned.exe` (182694156 bytes, SHA-256 `86feb2199ebcbaf1d45fe96740d38f41eb99739efa1c729c3f8b66c973b46b97`) was delivered.

## [0.1.7] — 2026-10-31 (official release)

- Added support for the Google Chromecast voice remote (Google TV model): the device page can scan, add, and select it, and the keys and device pages switch to the Google remote’s physical image and key layout according to the profile. Voice uses a private Bluetooth GATT service: hold the microphone button to record, and release to send.
- The Google remote’s key reports are not on the standard HID channel. Keys are received by the elevated HID input hook and then executed according to the keys-page mapping. The desktop process remains asInvoker and requests UAC only for this fixed worker process. The device and keys pages show the Google key names (YT / NF / 信源) and report-code descriptions.
- Device-page/keys-page details: the Google large image is reduced to 230px high on the keys page and the in-image drop shadow is removed; key-line endpoints now all land on hotspot centers; the 「通用设置」 title divider that previously drew only halfway was fixed.
- Removed the “Google remote (simulated)” channel and the fake device record with a fixed digest from early trial builds: this release keeps only real connections. Any old simulated entries that are read are discarded automatically and are no longer treated as a real device to pair with.
- The Google remote path comes from an upstream port. No real device was available to verify at release time, so users need to test with a real remote. The Xiaomi remote path is unaffected.
- The `MoteDeck2Vokie` plugin content is the same as 0.1.2; this release reissues the same plugin asset with the package.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3454 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. HID `--self-check`, and the main program `--dry-run` and `--qt-runtime-check`, all passed. The unsigned installer `MoteDeckSetup-0.1.7-unsigned.exe` (182355231 bytes, SHA-256 `f3c21c64797b2b4f7835d9ff2cca58b39fb4b37c190f4831fb70e2b76c27cbf5`) and the plugin package `MoteDeck2Vokie-0.1.2.zip` (20173 bytes, SHA-256 `d89d1e80d492a4dcf9ee4945dfe703d7269232d36154de91f8807f00988a92cf`) were delivered.

## [0.1.6] — 2026-10-30 (official release)

- Added long-press repeat for keys bound to the 「米家设备」 action: as long as the key has no separate long-press or double-click action, holding it repeats the same action once every 0.2 seconds (holding 「亮度+」 on a desk lamp keeps brightening it), and releasing stops immediately. The action is still executed by OpenMexia. The repeat cadence follows human operation rather than the keyboard’s 30ms typematic, and no backlog of requests is left after release. Keys that already have a separate long-press or double-click action are unchanged.
- Fixed the device page still showing 「点击“重新检查”」 even when the remote was already connected: that status previously used only the one-time Bluetooth probe result from startup, so a failed probe left a stale prompt forever. Now, when the service is actually connected to the remote, the live connection wins and 「已连接」 is shown directly.
- The `MoteDeck2Vokie` plugin content is the same as 0.1.2; this release reissues the same plugin asset with the package.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3454 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. HID `--self-check`, and the main program `--dry-run` and `--qt-runtime-check`, all passed. The unsigned installer `MoteDeckSetup-0.1.6-unsigned.exe` (181566773 bytes, SHA-256 `6e237de82c60364c97891758d3e116b0d8642140e83dde05e4d40ace7994ee69`) and the plugin package `MoteDeck2Vokie-0.1.2.zip` (20173 bytes, SHA-256 `d89d1e80d492a4dcf9ee4945dfe703d7269232d36154de91f8807f00988a92cf`) were delivered.

## [0.1.4] — 2026-10-29 (official release)

- Added OpenMexia integration: after 「连接 OpenMexia」 is clicked on the voice page (requires 0.1.11 or later), the keys-page action dropdown gains a 「米家设备」 group, with entries such as 「客厅灯 · 开灯」, and the remote key is then executed by OpenMexia. The app bar also gains an OpenMexia entry with a black icon; it follows the plugin and cannot be deleted or renamed. The connection state is remembered and restored automatically on the next start; if OpenMexia is not running, it is skipped silently. Communication uses only the local loopback address and a random port. The token is generated randomly by OpenMexia and written to `%APPDATA%\OpenMexia\mote-deck.json`; MoteDeck only reads it and does not store it.
- Added optional on-device offline speech recognition: 「语音识别…」 on the voice page can download the SenseVoice model (about 228MB, downloaded only once, and uninstallable at any time). While the microphone button is held, sherpa-onnx recognizes speech locally and the text is handed directly to OpenMexia, without going through an IME. Without the model, the original IME path is still used.
- Each voice key can set recording gain independently: 「自动」 normalizes to the peak of that utterance, and the slider has no effect when 「自动」 is selected; turning 「自动」 off allows a manual adjustment across seven steps from −3 to +3 (6 dB per step, 0 meaning no adjustment).
- Apps on the app bar can be held and dragged left or right to change order; the new position is saved on release.
- Plugin `MoteDeck2Vokie 0.1.2`: 「闪记」 is listed again and follows Vokie’s `quickNoteConfig` for a flash-note session. Voice-command sessions are handed to the plugin with `mode: "command"`. If the plugin refuses, the session falls back to press-to-talk. Sessions are recorded in `vokie-session.json`; when `handshake_ok` is true, a stale `session_stop` is resent to clear a stuck activeSession on the Vokie side.
- Runtime dependencies now include `sherpa-onnx 2.0.1` (Apache-2.0). The installer includes its runtime libraries (`onnxruntime.dll`, `sherpa-onnx-c-api.dll`, `sherpa-onnx-cxx-api.dll`, and the `_sherpa_onnx` extension). The recognition model is not bundled in the installer and is downloaded by the user as needed.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3451 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. The unsigned installer `MoteDeckSetup-0.1.4-unsigned.exe` (181530651 bytes, SHA-256 `b9d8d20497f7baca5a72d375cda229afd7d27049f80fb1a66e1274dfa986a198`) and the plugin package `MoteDeck2Vokie-0.1.2.zip` (20173 bytes, SHA-256 `d89d1e80d492a4dcf9ee4945dfe703d7269232d36154de91f8807f00988a92cf`) were delivered.

## [0.1.3] — 2026-10-27 (official release)

- The short-press threshold for built-in (non-plugin) voice keys was changed back from 0.15 seconds to 0.18 seconds: in real use, a normal light tap at 0.15 was easily judged as a long press, and accidental triggers increased. The same value is also the wait window for “delayed send”, so the moment speech can start after a press moved from 0.15 to 0.18 together with it. The long-press threshold for plugin voice keys remains 0.25 seconds.
- Fixed a hitch every time the user switched from the 「语音」 page to the 「按键」 page: leaving the voice page has to stop level monitoring and close the microphone stream, and that step blocked the UI thread synchronously for 8–25ms (the time PortAudio/WASAPI takes to reclaim the device), landing on the page-switch frame. The close is now deferred until after the current event is processed (`QTimer.singleShot(0, ...)`), so that frame is painted first. The close still runs on the UI thread and does not touch the audio stream across threads. In the same process, measured page-switch time dropped from 20–34ms to 2–3ms. The 13ms to enter the voice page and the one-time cost of first building the keys page are unchanged.
- The `MoteDeck2Vokie` plugin content is the same as 0.1.1; this release reissues the same plugin asset with the package.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3450 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. HID `--self-check`, and the main program `--dry-run` and `--qt-runtime-check`, all passed. The unsigned installer `MoteDeckSetup-0.1.3-unsigned.exe` (175950668 bytes, SHA-256 `6814492b7989fdd1bb90150e11fb82e5a00deeb3b6a66c3befdc8512fe703c99`) and the plugin package `MoteDeck2Vokie-0.1.1.zip` (19349 bytes, SHA-256 `84c3dd3a8de1fa72975f930f5ba94d3c712eb2fc7acc8b1ff4f7b2f7a3182594`) were delivered.

## [0.1.2] — 2026-10-27 (official release)

- Optimized voice-key short press for ChatterFly: the former global “short-press auto double-click” became a per-voice-key “short-press delayed send”. When it is on, no key is sent on press; a single shortcut is injected only after the short-press threshold is reached. Releasing inside the window discards the whole press and only switches voice mode, so the host IME receives no key at all. Previously a second key was sent on release to close the IME panel; now a short press never opens the panel, and it no longer races the IME’s own short-press/long-press judgment.
- The mode toast now dismisses when the IME input box actually appears: `input_method_watch_windows.py` was added, and once the toast is shown it is dismissed early as soon as a new top-level window appears. On the Vokie side, the plugin now returns `session_accepted` when the session is accepted, and MoteDeck dismisses the toast only after receiving it, instead of dismissing early when audio starts.
- In line with Vokie’s official revision that brought flash notes back, plugin `MoteDeck2Vokie 0.1.1` lists 「闪记」 again, reads Vokie’s `quickNoteConfig`, and defaults the shortcut to `ralt+n`. If this key is not needed, it can be turned off or deleted independently in the voice-key list.
- Long-press/short-press thresholds were lowered on both sides to reduce speech-start latency: the short-press threshold for built-in (non-plugin) voice keys dropped from 0.35 seconds to 0.15 seconds, and because it is also the wait window for “delayed send”, voice opens sooner after a press. The long-press threshold for plugin voice keys dropped from 0.35 seconds to 0.25 seconds; a short press still only switches mode.
- Fixed new voice keys reusing a vacated number and inheriting the old shortcut: new keys are always appended after the current maximum number.
- Fixed the keys page showing an empty app list after a cold start until the voice-page profile manager dialog was opened first. The former “short-press auto double-click” switch on the voice page was replaced by a 「语音键帮助」 entry.
- Profile loading is compatible with the new optional field `short_press_resend`. Old profiles and export files are still read as before.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3450 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. HID `--self-check`, and the main program `--dry-run` and `--qt-runtime-check`, all passed. The unsigned installer `MoteDeckSetup-0.1.2-unsigned.exe` (175953041 bytes, SHA-256 `5dc02fb215032bf80aeb2ab411d88fac710ca623dcf78e07a8a32247deddc6c6`) and the plugin package `MoteDeck2Vokie-0.1.1.zip` (19349 bytes, SHA-256 `e30d657eec14c1c0d8cab1f084a577ff34966511b5e46f86a0727372a3fd9311`) were delivered.

## [0.1.1] — 2026-10-26 (official release)

- Added a direct Vokie plugin connection, and first published the plugin `MoteDeck2Vokie 0.1.0` with this release: `vokie_bridge.py` was added. MoteDeck listens as the server on a random port on `127.0.0.1`, handshakes with the plugin using a shared token and the discovery file `vokie-bridge.json` in the config directory, and the two sides exchange newline-delimited JSON messages. The plugin synchronizes Vokie’s voice modes into MoteDeck voice keys. Remote audio is sent to the plugin directly as 16 kHz mono PCM in base64 and no longer goes through a virtual sound card. The connection can optionally be restored automatically at startup (`voice_plugin_auto_connect`). The voice page gained an 「外部应用程序支持」 dialog with the Vokie website, plugin download, and OpenMexia entry points.
- Voice keys became an addable/removable list `voice_key_configs`: rename (up to 32 characters), move up or down, per-item enable/disable, and delete are supported. `voice_slot_hotkeys` is reduced to a compatibility mirror of the first two items. Old config files are migrated automatically on read, and disabled keys remain in the list and in profiles. Voice keys brought by the plugin carry a plugin mark, have locked shortcut mappings, and cannot be deleted. Those keys are cleaned up uniformly when the plugin disconnects, and each falls back to its native shortcut.
- Plugin voice keys are distinguished by long press: the plugin session opens only after the key has been held for 0.35 seconds. A 0.8-second ring pre-roll buffer is kept during the press and is flushed when the session opens, so the first spoken word is not lost. Releasing before the threshold counts as a short press: only the next voice mode is selected and the mode toast is shown; Vokie is not invoked.
- Added the voice-mode toast `voice_mode_toast_windows.py`: the current mode is shown when a short press switches mode. When the plugin starts a session, the new `WM_TOAST_HIDE` immediately dismisses the toast so it does not cover the Vokie UI.
- Profiles were raised to schema 6: each profile stores the complete voice-key list (including order and disabled items). The single-item export format was raised to schema 3, and the full-package export to schema 2. Older profiles and exports can still be read in, and historical fields are filled in as they were.
- Fixed plugin voice keys falling back to the wrong shortcut for injection when “plugin not connected”, “socket write failed”, or a disconnect race occurred: fallback now injects the key’s own shortcut, and fails outright if the key has no shortcut of its own, instead of borrowing another voice key’s binding.
- The feedback capsule at the bottom of the settings window is now a `Popup` attached to `Overlay.overlay` (`z: 1000`), so save prompts are no longer covered by a dialog’s gray mask.
- Plugin voice-key rows on the voice page now include 「该按键来自 Vokie，默认使用插件通信，不可编辑快捷键映射」, and the communication-method description at the bottom of the plugin page was updated to an accurate description of a local-loopback direct connection.
- The sole official build entry `build/build-candidate.ps1` completed the full gate (3444 unittests, 11 skipped by environment condition, the rest passed) and the frozen build. Artifact verification in `check_native.py`, `--dry-run`, and `--qt-runtime-check` all passed. The unsigned installer `MoteDeckSetup-0.1.1-unsigned.exe` (175916844 bytes, SHA-256 `06d5aaf6124ff386d921e24915019c9ce397ba1cffe6f82d1ceb99c437a7f4f5`) and the plugin package `MoteDeck2Vokie-0.1.0.zip` (19128 bytes, SHA-256 `839b114be7dc557495ab303f8385f1bcd8fe3126f8c4a82218e88586210de733`) were delivered.

## [0.1.0] — 2026-10-17 (rewrite batch, checkpoint pending live verification)

- RC003 Windows client rewrite delivery: the product model was converged to R1–R4 in `RC003-重写开发文档.md`, and `WINDOWS-ARCHITECTURE-LEDGER.md` was synchronized. The internal version became `0.1.0`, and the new release tag is `v0.1.0`.
- Removed the IME (provider) concept: voice settings now have only 「语音1」 and 「语音2」 plus two shortcut-capture buttons. The voice backend was converged from multiple IME-dispatched implementations into a single implementation that performs down/up for the shortcut the user captured.
- Per-key selectable injection backend: `injection_backend.py` was added, and each key independently chooses between `SendInput` (the default, with unchanged behavior) and `Interception`. `interception_driver_install.py`, `interception_runtime_windows.py`, and `build/fetch-interception.ps1` were added to handle driver install, caching, and runtime injection. They only send, and do not filter, so they do not contend with existing system-level remapping for the device.
- Voice keys became two slots plus short-press latch / long-press hold: a short press opens the mic and keeps it open until the next press; a long press closes the mic on release. Per-device (Xiaomi/Google) voice semantics and the “short-press type / long-press type” configuration were removed.
- Key configuration became “global + per-app”: `app_profiles.json` (schema 4) replaced `mapping_presets.json` (schema 3, read-only migration, the old file is not rewritten). Global mappings continue to use `key_bindings.json`. An app profile stores only overrides, and keys not listed fall back to the global mapping. The keys page became a top app bar plus hotspots on the remote photo, and edits are saved automatically.
- Google/Chromecast remote support was removed entirely, including its dedicated source, device profiles, image assets, and related tests. Public documentation was updated to remove the corresponding wording. The config schema was raised from 17 to 18, and old fields were migrated.
- Fixed an upgrade-compatibility defect: schema 18’s retired per-device fields (`voice_shortcut_enabled` / `voice_trigger_mode` / `voice_program` / `voice_hotkeys_by_provider` / `remote_recording_mode`) previously caused a `config.json` written by an older version to be judged invalid, putting the UI into a read-only preview and pausing saves and the remote service. This is now “readable but discarded” — the old file opens as written, live settings are kept, retired fields are stripped at the end of the read and physically cleared on the next save, and an old `toggle` shortcut is still not reinterpreted as a hold key. Truly illegal records (such as `{"address": "raw"}` or an out-of-range recording duration) continue to be rejected fail-closed.
- Fixed a false report from Interception driver detection: when the official installer registers the two kernel services `keyboard` / `mouse`, it does not write an `ImagePath` value, but detection required that value to exist, so a successful install was misjudged as not installed (the UI prompted 「未检测到 Interception 驱动，仅可用 SendInput」, and the install flow reported 「退出码 0 但注册表中未发现完整过滤驱动」). The issue still reproduced after a restart. The rule is now: if the service key exists but has no `ImagePath`, Windows inference is used and the file is checked at `System32\drivers\<name>.sys`. A missing service key or missing driver file is still judged as not installed, keeping fail-closed behavior.
- Fixed “the whole keyboard stops working after installing or uninstalling the driver and rebooting”: the live machine was Windows 11 with Memory Integrity in Windows Security (HVCI, `HypervisorEnforcedCodeIntegrity\Enabled=1`) turned on. Interception is a 2018 keyboard/mouse-class upper filter driver with a known defect on Windows 11 — even when the app is not using it, once installed it applies kernel-level filtering to the keyboard/mouse classes and may leave the kernel stuck in the filtered state without restoring control (external report: Microsoft Q&A 5871580). Local HVCI then prevented it from loading, creating a latch of “filter registered, driver not started”. Because this is a device-class filter, **all keyboard devices fail at the same time** (a Logitech USB-receiver keyboard and the laptop’s built-in keyboard failed together). The application itself was not the cause: startup does not install or uninstall the driver and does not create a kernel context (`interception_create_context` exists only briefly when sending an injection, and `set_filter` / `receive` are never used), and the app’s low-level keyboard hook also does not swallow ordinary keys. Uninstalling the driver (deleting the service key and `UpperFilters`) triggers PnP re-enumeration, after which **recovery is immediate and no reboot is required**. The trigger timing (“it fails as soon as the app is opened”, “key capture inside the app can still read the keyboard”) still needs to be distinguished on a live machine: the low-level hook still seeing keys means input reached win32k, which is not entirely consistent with “the driver swallowed input in a clean filtered state”, and is suspected to be a half-failed latch of the driver on Win11. The fix has three parts: (1) `interception_driver_install.py` hard-refuses `/install` when Memory Integrity is on, gives actionable guidance for turning Memory Integrity off, and writes the install log; uninstall is never blocked (the only fallback path is kept); (2) `driver_ready()` in `interception_runtime_windows.py` treats Memory Integrity as a hard block; (3) the unavailability reason was changed from “registered, waiting for reboot” to “blocked by Memory Integrity” (`driver_blocked_by_memory_integrity`). The UI prompt was updated accordingly and now includes 「或在此卸载驱动立即恢复键盘」, so the user is not directed to a reboot that would leave the keyboard dead. Matching regression cases were added. Targeted `test_interception_driver_install.py` (8 cases) and `test_injection_backend.py` (57 cases) passed, and the full `build/build-candidate.ps1` gate passed.
- Unified long-press semantics and fixed voice-key long press (same-version rebuild 3 in this batch): the repeat allowlist for direction, Backspace, volume, and wheel, and the exception that “a custom combo is tapped only once”, were removed. For every key with no configured long-press action, only that action’s own key-down is repeated while the key is held (sustained); a full tap is not replayed, and no key-up is sent. Keys with a configured long-press action still switch at the 0.550-second threshold. The two voice-key paths stay in sync: the real key edge is still handed to the IME to judge short press/long press, while the app controls the microphone with short-press latch and long-press release-to-close. Because an injected key-down does not trigger native Windows typematic (`SendInput`, `keybd_event`, and Interception are the same), `voice_shortcut_session.py` actively repeats the same shortcut key-down while held, at the system keyboard repeat rate (20–65 ms), with the first repeat delayed 0.550 seconds to align with the long-press threshold. Repeats go through the new `key_repeat`, skip the physical-key pre-check, and are stopped first on key-up/release/cancel/failure. During a latch, an additional voice key no longer repeats MIC_OPEN and does not close the shared microphone stream.
- The sole official build entry `build/build-candidate.ps1` completed the post-compile full check and application packaging: 3325 cases, 11 skipped by environment condition, the rest passed (485.901 seconds). 87 business native modules and the internal archives of both EXEs verified successfully. The unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装.zip` was delivered. The actual source, digests, and manual boundaries are in the 「0.1.0 重写批次本地测试包」 section of `TESTING.md`. Live acceptance (physical keys, text appearing on screen, automatic per-app switching, and Interception driver install) still awaits the user and was not pushed or published.
- Key repeat was split by injection method, and the microphone short-press latch was corrected (same-version rebuild 4 in this batch): (1) Direction, Backspace, and volume restore repeat under `SendInput` (the default). Each repeat while held replays a full tap (down+up), because `SendInput` injection does not trigger native Windows typematic. Only `Interception` (driver-level) stays sustained: while held, only that action’s own key-down is repeated, and one key-up is sent on release, because driver-level injection simulates a Windows long press. Element navigation is still treated as a tap. Actions not on the direction/Backspace/volume list (custom combos, ESC, the menu key, and others) remain sustained. (2) When there is no physical HID edge, press/release for the voice key is inferred entirely from the BLE audio lifecycle (ATVV `MicButtonPressed` has a press only, with no matching release opcode; release is inferred from `AudioStopped`). That path previously did not call the gesture `on_press`, so a short press could not latch. Now both ATVV claim and the `AudioStarted` fallback claim advance the gesture state machine. When “held and no physical voice source is down”, `AudioStopped` uses `on_release` to judge a short press (LATCH) or a long press (CLOSE). A second physical short press during a latch ends the session and closes the mic through `_close_latched_voice_session_locked`: a short press keeps the mic open until the next short press, and a long press keeps the mic open until release.
- Rebuilt with `build/build-candidate.ps1` and passed the full gate (3352 cases, 11 skipped by environment condition, 431.801 seconds). The unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装-重打4.zip` (153601686 bytes) was delivered. Source, digests, and live-verification boundaries are in the same section of `TESTING.md`. Not pushed or published.
- The element-navigation toggle is no longer silently swallowed at the driver level: previously the `inject_mode=interception` branch was ordered before the `element_navigation_toggle` branch, and driver-level delivery only supports ordinary keys and mouse actions, with no fallback on failure, so an element-navigation toggle configured for the driver level never showed the overlay (historical log `interception action unsupported: action=element_navigation_toggle`). Now only actions that can actually be delivered at the driver level (a key with a resolvable scan code, or a mouse action) take the driver-level branch. Element navigation, Quicker URI, open-app, and voice actions always fall through to their own handlers. The settings UI also forbids choosing the driver level for non-ordinary key actions and shows a dedicated prompt. Media keys (volume / mute / play-pause) were given their real scan codes with the E0 prefix, so the driver level can actually deliver them, and the UI no longer reports them as “driver level not supported”.
- The first element-navigation popup no longer waits empty for a long time: when the cache was unavailable, a cold scan previously ran an unbounded full accessibility enumeration and submitted nothing if interrupted, so the first element-navigation press after switching to a new window took a long time to show the overlay. A cold scan now scans within a bounded budget (1.0 second) and is allowed to submit a partial result. When the budget is exhausted the overlay is shown first, and the existing background refresh fills in the rest. Only if the budget yields no usable target at all does it fall back to one complete enumeration, and only if that also yields nothing is it cancelled.
- Removing an app in per-app settings now requires a second confirmation: the 「×」 on a chip previously deleted that app’s key layout on a single click with no undo. It now first shows a 「移除应用程序？」 confirmation (which can be cancelled), and only deletes and reports the result after confirmation.
- The short-press latch for extra voice keys (voice 1 / voice 2 mapped to a key other than the microphone button) was completed: when a short press was released only after the device had already closed its short stream, the latch state was previously marked “latched” without keeping the mic open — PCM forwarding stayed off, the running state stayed inactive, and the device stream was not requested again. Short-press-latch teardown now matches the physical microphone button: PCM forwarding and “voice active” are kept, and the mic is requested again if the device stream has already stopped. If the device ends the stream again during the latch, it is requested again until the next short press closes the mic. A new regression case covers short-press latch when “the device stream has already stopped while held”.
- `build/build-candidate.ps1` completed the post-compile full check (3357 cases, 11 skipped by environment condition, 536.460 seconds). 87 business native modules and the internal archives of both EXEs verified successfully. `build/package-local-test.ps1` delivered the unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装-重打5.zip` (153610254 bytes, ZIP SHA-256 `7F18B6927CC6A9DB392A808C78FF221DFDFA0C7620BB83313F2033E8F36F932E`, EXE SHA-256 `1364517EE6D341C32D5E9A4932D7A0C990BC35874F54497ADB09F2FFCFA91FB0`, 2207 unpacked files). Live acceptance still awaits the user. Not pushed or published.
- Voice input was changed to two modes (same-version rebuild 6 in this batch): **mode 1** still uses the remote’s built-in microphone, but is narrowed to “only the remote microphone button + long press only + voice 1 only” — voice actions on keys other than the microphone button no longer take effect, and `voiceSlotEditable()` makes voice 2 read-only in the UI. After the microphone button is pressed, the shortcut is injected only after `_voice_tap_guard_seconds` (default 0.55 seconds, equal to `VoiceGestureLatch.DEFAULT_TAP_MAX_SECONDS`). Releasing sooner than the threshold sends no shortcut at all, only `MIC_CLOSE`, so a third-party IME is no longer startled into popping up by a short press. **Mode 2** uses a microphone plugged into the computer: `local_microphone_windows.py` captures with `sounddevice.RawInputStream` (16 kHz mono int16, 480 samples/block), hands each block to the same `_on_pcm_frame` playback/resample path, discards remote PCM, and does not send `MIC_OPEN`/`MIC_CLOSE`. In this mode, voice 1 / voice 2 can be bound to any key, and short-press latch and long-press hold work as before. New config fields `voice_input_source` (`remote` / `local`) and `voice_local_input_device` were added (mode 1 always normalizes the latter to empty, because the microphone is the remote itself). The settings page gained a 「语音输入」 mode switch and a 「本机麦克风」 device dropdown (with refresh/enumeration). The test base class sets the guard threshold to 0 so existing voice cases are not forced to wait 0.55 seconds.
- Key-configuration profiles were upgraded to a “full package that includes the voice mode” (same-version rebuild 6 in this batch): `app_profiles.json` was raised from schema 4 to **schema 5**. Besides key mappings and custom apps, each profile now also carries the `voice_input_source` / `voice_local_input_device` in effect at save time. List rows gained `mode_tag` (mode 1 shows 「模式1」, mode 2 shows 「模式2 · <麦克风名>」) and `label` (`名称（模式1）` / `名称（模式2 · USB 麦克风）`). Automatic tags are not part of the name when renaming. Applying a profile also switches the voice mode and microphone. In mode 1, if the profile has a voice action on a key other than the microphone button, or has voice 2, `voice_conflicts()` lists them key by key and the apply is rejected (「模式1 只能用遥控器的话筒键触发语音1；请先把这些按键上的语音操作改掉：…」). The UI also shows a red-text prompt, and the live key layout is left unchanged on rejection. The voice page gained a 「配置档案」 section: apply, update, rename, duplicate, delete (delete goes through a confirmation that states it cannot be undone), and export one item. The bottom also has 「保存当前为配置」, 「导出全部」, and 「导入配置». One-click export uses the new `AppProfileStore.export_library()`, in the `RemoteMic.profile-library` format (`LIBRARY_SCHEMA_VERSION = 1`), and includes the current global mappings, the voice mode, and all profiles. Writing into the data directory is rejected.
- Fixed the root cause of element navigation “hitching” under per-app configuration (same-version rebuild 6 in this batch): Chromium-like windows keep repainting, so `dirty_windows` always considered the window dirty, the cache was never reused, and every target switch fell back to a full UIA enumeration that blocked the target app’s UI thread. Global configuration has no per-app switch, so it was not triggered. `_cache_is_reusable()` gained the keyword arguments `ignore_dirty` / `max_age`. After a normal reuse fails, `_scan()` adds a geometry-alignment check that “ignores the dirty flag, for at most 60 seconds (`_ALIGNED_CACHE_REUSE_SECONDS`)”: if the window rectangle and geometry anchor still match the cache, the overlay is shown from the cache immediately. Drift past the TTL is then corrected by the existing background refresh, so the first frame no longer waits on a full scan.
- `build/build-candidate.ps1` completed the post-compile full check (3378 cases, 11 skipped by environment condition, 480.317 seconds). 88 business native modules and the internal archives of both EXEs verified successfully. `build/package-local-test.ps1` delivered the unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装-重打6.zip` (153738252 bytes, 2228 files, ZIP SHA-256 `933148849D5687158818400DC5362A665A182C851F6DA7A314D421F0E3D6676B`, EXE SHA-256 `C26CAF78908F8781D3D91458756B9E876FE451271B141847C6CA8A0306718862`). Frozen-helper and main-program self-checks passed, and the old package was kept. Live acceptance still awaits the user. Not pushed or published.
- The mode 1 short-press guard now covers every trigger path (same-version rebuild 7 in this batch): the guard previously hung only on the physical HID edge, but RC003 often first sends ATVV `MicButtonPressed` or starts the audio stream directly, and those two paths injected the shortcut immediately. `AudioStopped` also had no guard check and judged the gesture as a short-press latch, so the IME was still startled by a short press. Now both the ATVV trigger and “audio stream arrived first” arm the 0.55-second guard and inject only once when it expires. If the guard has not elapsed and no physical voice source is held, `AudioStopped` discards the entire press — only `MIC_CLOSE` is sent, the gesture is cleared, and no latch is entered. The intercept is before `_voice_shortcut.apply` and is independent of the injection backend: both `SendInput` and driver-level (Interception) short presses inject nothing, so the IME can only receive a long press.
- Voice-page profiles were moved into a dialog (same-version rebuild 7 in this batch): the page now keeps only a 「配置档案」 entry row and a 「管理配置…」 button. The profile list, apply/update/rename/duplicate/delete confirmation, single-item and one-click export, and import are all in `SettingsDialog`, so the page is no longer stretched by a long list.
- Fixed overlapping text on the voice page (same-version rebuild 7 in this batch): the 「本机麦克风」 row no longer reserves a status column or an action column, and the editor column is fixed at 300 px. The help copy on the 「语音模式」 and 「本机麦克风」 rows was shortened so the help column is no longer pushed out of view by the dropdown and the 「刷新」 button.
- `build/build-candidate.ps1` completed the post-compile full check (3383 cases, 11 skipped by environment condition, 478.646 seconds). 88 business native modules and the internal archives of both EXEs verified successfully. `build/package-local-test.ps1` delivered the unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装-重打7.zip` (153740095 bytes, 2228 files, ZIP SHA-256 `C56CAC5BEA01F9145124740729B41873FBA9800985DDBD3079DEDB83FA6EDC3A`, EXE SHA-256 `C9AF3FB492F36E3483A033E5C2DEC007CB3CF0E49DAE9E339B0007118A5EF551`). Frozen-helper self-check and the main program `--dry-run` / `--qt-runtime-check` passed, and the old package was kept. Live acceptance still awaits the user. Not pushed or published.
- Mode 1 voice keys dropped the short-press guard and now fire on press (same-version rebuild 8 in this batch): users reported having to wait 0.55 seconds after press before the IME appeared, which felt like a hitch. `_VOICE_TAP_GUARD_SECONDS` and the entire guard (`_arm_voice_tap_guard_locked` / `_voice_tap_guard_active` / `_cancel_voice_tap_guard_locked` / `_voice_tap_guard_expired` / `_drop_guarded_voice_press_locked` and the test stand-ins) were removed. The three paths — physical HID edge, ATVV `MicButtonPressed`, and `AudioStarted` as the first trigger — all inject the shortcut key-down at the instant of press, and key-up is sent immediately on release (physical up or `AudioStopped`), so the IME pops up with zero delay. Mode 1 supports long press only, and a short press no longer latches: both release paths force `VoiceGestureDecision.LATCH` to `CLOSE`, so the UI does not keep showing “recording” after the device stream has already stopped. The trade-off (accepted by the user) is that a short press still lets the IME receive a very brief press.
- `build/build-candidate.ps1` completed the post-compile full check (3382 cases, 11 skipped by environment condition, 463.599 seconds). 88 business native modules and the internal archives of both EXEs verified successfully. `build/package-local-test.ps1` delivered the unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装-重打8.zip` (153731457 bytes, 2228 files, ZIP SHA-256 `D1BC3BF43F3DB47360ADC9FE1F6C9496FDCA6E5EB4044D942178324FB9D43369`, EXE SHA-256 `0C4C1461C4AC05B9021DCEBA2D2B46958F02F57F24B6AFE9DD240F3EFF40C077`). Frozen-helper self-check and the main program `--dry-run` / `--qt-runtime-check` passed, and the old package was kept. Live acceptance still awaits the user. Not pushed or published.
- Mode 1 short-press compensation became an optional automatic double-click (same-version rebuild 9 in this batch): after rebuild 8 removed the guard, a mode 1 short press still let the IME receive a very brief press and pop up the panel. To hide the short-press effect without restoring the delay, a global setting `voice_short_press_dismiss` (default `False`) and a voice-page 「短按补偿」 switch (shown only in mode 1) were added. When on, a mode 1 short press immediately sends the same shortcut again on release, forming an automatic down/up/down/up double-click that lets the IME close the panel it just opened. A long-press release sends only the original key-up and does not add a second press. Mode 2 is not involved at all. The extra press is performed uniformly by `_dismiss_short_voice_press_locked()`, called once after the short-press decision (`LATCH` forced to `CLOSE`) on both release paths (physical release and `AudioStopped`), and only once. It is off by default because on some IMEs a double-click reopens the panel or switches to another state, so the user must decide according to the IME.
- `build/build-candidate.ps1` completed the post-compile full check (3390 cases, 11 skipped by environment condition, 472.864 seconds). 88 business native modules and the internal archives of both EXEs verified successfully. `build/package-local-test.ps1` delivered the unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装-重打9.zip` (153737788 bytes, 2228 files, ZIP SHA-256 `E5899886017FE3BD9BF0A65C0D8F22133D87B7C209384967186CA42CFC454648`, EXE SHA-256 `35D745B4111D5DC4F87D5657CF7D63A2A2DC0A29CCC3B8C878EE3B7971D6C3AA`). Frozen-helper self-check and the main program `--dry-run` / `--qt-runtime-check` passed, and the old package was kept. Live acceptance still awaits the user. Not pushed or published.
- Fixed 「短按补偿」 not taking effect under driver-level injection (same-version rebuild 10 in this batch): live logs showed the extra press did run, but only about 3 ms passed from the first release (`.369`) to the end of the extra press (`.373`). Under driver-level (Interception) injection the IME panel had not actually been created yet, so the second key was swallowed as a repeat and the switch appeared to do nothing. `_dismiss_short_voice_press_locked()` now schedules a daemon timer on a human double-click cadence: key-down is sent 90 ms after release, held for 30 ms, then key-up (`_VOICE_SHORT_PRESS_DISMISS_DELAY_SECONDS` / `_VOICE_SHORT_PRESS_DISMISS_TAP_HOLD_SECONDS`). When the timer fires, it rechecks inside `_voice_shortcut.lock` that “it is still mode 1, the switch is still on, there is no new held session, and no physical source is still down” before sending the extra press. If the user holds the microphone button again, this extra press is abandoned. The release timer is stored separately and is not cancelled by the next short press, so the extra-press key-down is not left in a held state. `_release_voice_shortcut_edge_locked()` gained an explicit `inject_mode` parameter, so the extra-press down/up pair uses the same backend (`SendInput` or driver-level) and no longer implicitly depends on `pending_inject_mode`. A new driver-level regression asserts that all four key events go through `send_hold_tokens_down/up`, with no mixed-in `SendInput`, and covers the delay, hold duration, and “abandon if the microphone button is held again before the extra press”.
- `build/build-candidate.ps1` completed the post-compile full check (3392 cases, 11 skipped by environment condition, 462.535 seconds). 88 business native modules and the internal archives of both EXEs verified successfully. `build/package-local-test.ps1` delivered the unsigned desktop portable ZIP `MoteDeck-Windows-0.1.0-免安装-重打10.zip` (153749107 bytes, 2228 files, ZIP SHA-256 `581A90D28E1D08CBEC76DE252E1FE2459C8152E279DD13909445D2B2C6D6E112`, EXE SHA-256 `743AF97862541BCCB73BBC90A9FE06AECCE128BB7CC5E4DA44555CF4A9938328`). Frozen-helper self-check and the main program `--dry-run` / `--qt-runtime-check` passed, and the old package was kept. Live acceptance still awaits the user. Not pushed or published.
- Unified the product name to MoteDeck and switched distribution to an installer (same-version rebuild 11 in this batch): the product name is uniformly `MoteDeck` (the “+” and “win版” suffixes were removed). The window title, EXE, package directory, shortcuts, and documentation all use the same `product_identity.DISPLAY_NAME`. Old `MoteDeck win版 <版本>.exe` and `MoteDeck <版本>.exe` are still recognized as the current layout, and an upgrade can take over the old startup item and permission helper. The runtime directory was changed to the English `app`, the help directory to `docs`, and the portable readme to `README.txt`. The install directory became `%LOCALAPPDATA%\MoteDeck`; configuration and logs remain in `%LOCALAPPDATA%\RemoteMic\RC003`. Distribution changed from “unzip and run” to an Inno Setup installer: after install, Start Menu and desktop shortcuts are created, and a standard uninstall entry is registered in Windows Settings → Apps. After PyInstaller and the frozen self-check, `build/build-candidate.ps1` now compiles `MoteDeckSetup-<版本>-unsigned.exe` directly. `build/package-installer.ps1` was added to verify/copy the installer and generate `SHA256SUMS.txt`. CI installs Inno Setup through Chocolatey and then uploads the installer. The icon was changed to a blue rounded-rectangle background plus a white minimal line-art remote (offline state: gray background with a slash), and multi-size ICOs were regenerated. Check for updates now queries Releases on `HZDavy/MoteDeck` and supports “installer-only” publications (portable ZIPs remain compatible). 「使用方法」 now opens the project’s own site `https://github.com/HZDavy/MoteDeck/`. The README was rewritten in the OpenMexia style.
- `build/build-candidate.ps1` completed the post-compile full check (3392 cases, 11 skipped by environment condition, 437.833 seconds). 88 business native modules and the internal archives of both EXEs verified successfully, and the Inno Setup installer compiled successfully. `build/package-installer.ps1` delivered the unsigned desktop installer `MoteDeckSetup-0.1.0-unsigned.exe` (105347179 bytes, SHA-256 `88B0D2AF722D5A56D51A3464694AD8353807C250206A06771EAA95D9870C94AE`) and `SHA256SUMS.txt`. The frozen-helper self-check and the main program `--dry-run` / `--qt-runtime-check` passed. Live acceptance still awaits the user. Not pushed or published.

## [1.0.91] — 2026-10-13 (official release)

- Promoted the completed `.91` to an official release. The product code is unchanged. The built-in version, window, EXE resources, and download name are unified as `1.0.91`. `main` and the incrementing sequence continue to be used.
- Fixed automatic shortcuts not updating promptly after a device switch, and voice-page / mode reads being lost because the system was busy. Manual values and the WeType “refresh only when actively opened” rule were kept. This also includes the earlier mainline work on the four mouse long-press actions, key-configuration management, direct Chatterfly start/stop, the new Doubao version adaptation, and capture fixes.
- Reused the complete post-compile self-check from `.91`, and added verification of official metadata, the frozen program, the basic window, and the official ZIP. Concrete automatic results, source digests, and cloud-publish status are in `TESTING.md`. The user-specified “toast appears but text does not enter the target” item remains deferred. Other live-device, on-screen text, long-running, and cross-machine items are not rewritten as passed.
- Published an unsigned portable ZIP and `SHA256SUMS.txt`. Old tags, packages, and contribution records were kept. The user approved PR #14 as a public exact-commit exception for an ordinary mailbox; the remaining privacy gates stay in effect.

## [1.0.91-candidate.91] — 2026-10-13 (local test build, pending live verification)

- Fixed old automatic shortcuts not being recalibrated promptly after a device switch, and automatic-read requests being lost when entering the voice page or switching recording mode while busy. After the system is idle, a follow-up read is issued and duplicate requests are merged; invalid results are not written back.
- Globally reviewed the related entry points for both remotes and IMEs. Manual values still take priority, a failed read keeps the previous value, and WeType is still refreshed only when settings are opened actively. Audio and recognition were not changed. “Toast appears but text does not enter the target” remains deferred at the user’s request.
- Incremented from `.90` along the official mainline and produced an unsigned desktop portable ZIP. Of 4124 full-check cases, 8 were skipped by condition and the rest passed. Live checks of the new version’s device switch, automatic update, on-disk write, duplicate start, reopen/exit, and package verification passed. Detailed source and manual boundaries are in the “1.0.91 本地测试包” section of `TESTING.md`. The old package was kept. Not pushed or published.

## [1.0.90-candidate.90] — 2026-10-12 (local test build, pending live verification)

- Long-press mappings gained press-and-release for mouse left, right, X1, and X2, including cancel cleanup, multiple keys sharing the same mouse button, and a retry when release fails. Existing gestures and repeat for ordinary keys were kept.
- Added 「管理按键配置」 next to 「恢复内置默认」, reusing the two-level device-selection panel style. Two rows provide the profile list / apply profile, plus duplicate, rename, delete, and JSON export/import. The default first item 「26-1012 自动保存」 follows the current settings; named copies stay unchanged. The separate save entry was removed. The profile actually in effect is bold and check-marked in the list, and is retained across restart. Copies can all be deleted; the auto-save item is permanent. Import does not apply directly, and no cyclic switching was added.
- Fixed the configuration list failing to appear when an old mapping contained a disabled action, and an already-saved import being wrongly reported as failed because of a list-refresh error. Copy/export of the automatic item is still strictly validated, and unsaved-mapping protection was kept.
- Configuration help was shortened to 1–2 lines. The management entry in the keys footer keeps the six-character button width. Other buttons follow their own rules for a vertical action column, equal-width layout, or a compact horizontal row.
- Chatterfly now starts and ends recording directly, and confirms the toast for this turn. Shortcut reading is kept for keyboard comparison. Physical remote audio and on-screen text still await acceptance. The issue of old automatic shortcuts not being recalibrated promptly after a device switch has not been changed yet.
- Fixed shortcut capture missing the primary key because of interference from foreground Raw Input, and the keys-page scrollbar covering function cards. The 「打开微信」 mapping preset was removed; old configurations remain compatible.
- The Xiaomi source development edition continues to use a normal-privilege main UI, with a short-lived authorization child process requesting key permission. 「重新授权」 is offered after cancel/failure. Ordinary keys on this machine have already been confirmed by the user.
- This version was incremented from `.89` along the official mainline, and an unsigned local portable ZIP was produced. Of 4113 full-check cases, 8 were skipped by environment condition and the rest passed. The live program window and package verification passed. Verification and manual acceptance are collected in the “1.0.90 本地测试包” section of `TESTING.md`, and in `CHECK-MAPPING-PRESETS-001` and `CHECK-CHATTERFLY-001`. The official download remains `.87`.

## [1.0.89-candidate.89] — 2026-10-10 (integrated local test package, pending live verification)

- Completed the steps for Google voice-subscription revocation and resource cleanup, including numeric errors and the first-failure / current-failure distinction. Crash-collection results and a fixed unavailability reason enter the existing fault report. New fields use allowlist redaction. The original detection, notification, retry, and exit protections were kept. This does not claim that a cross-machine voice failure or a real crash has been fixed.
- Fixed accidental release-and-repress during a WeType hold, missed recognition on a slow start, and lost observation when the key was released and pressed again quickly. Judgment is based on this turn’s actual recording session; when unknown, the hold is kept and the situation is reported accurately. Mute protection applies only to a self playback session that was confirmed in this turn, whose identity matches, and that was not already muted. Google WeType keeps the original start timeout.
- Adapted Doubao IME 0.9.2.7’s exact module, callback layout, and stop parameters. The old-version adaptation, unknown-version rejection, and session-cleanup protections were kept.
- For physical up/down/left/right keys mapped to direction actions, the long-press repeat interval was shortened from 100 ms to 65 ms. Immediate move on press, repeat after 350 ms, and stop on release were kept. The speed-up is not applied when a direction key is changed to another action.
- An unsigned local portable ZIP was produced from the integration commit. The complete compile-form check ran 4029 cases; 8 were skipped by environment condition and the rest passed. Live program and package verification passed. Source, digests, and manual boundaries are in the “1.0.89 本地测试包” section of `TESTING.md`. The original `.88` ZIP does not include the four later change groups above. The official download remains `.87`.

## [1.0.88-candidate.88] — 2026-10-10 (Chatterfly compatibility, local test package pending live verification)

- Completed automatic reading of Chatterfly voice shortcuts, keeping left and right modifiers. Compatibility sending of simulated keys for remote voice was improved. Actual toasts, audio, and on-screen text still await verification on a real device.
- Filtered background-check signals during shortcut capture, and kept capture-callback diagnostics. Manual capture on a normal program still misses `0`; this release does not claim that issue is fixed.
- Integrated the ordinary-key scan-code fix and Xiaomi device-discovery failure diagnostics already on the mainline after `.87`. This package added no new product-feature changes; it only corrected a test-isolation omission and stale UI assertions found during the build.
- An unsigned local portable ZIP was produced. Program self-check and package verification passed. It was not uploaded or published. The official download remains `.87`. Concrete source, verification, and manual boundaries are in the “1.0.88 本地测试包” section of `TESTING.md`.

## [1.0.87] — 2026-10-03 (official release)

- Fixed confirm, right-click, and release cleanup failing in a chain after element-navigation native-input parameters were overwritten by the ordinary-key sender. An exception while probing a single coordinate continues to check the other safe points. Protections for physical-mouse occupancy and child-control avoidance were kept.
- Completed diagnostics for navigation-command accept, discard, coordinate probe, native send, and cleanup results. Ordinary exit logs keep the original exception type, and continue to be exported through the existing log ZIP.
- Fixed accumulated-duration drift for audio output at a non-integer-multiple sample rate. Update checks support constrained pagination. A log export with no valid content now clearly prompts 「暂无日志」, and directory protection was strengthened for an independent element-navigation source export.
- The user authorized a direct official release, continuing to use `main` and the incrementing sequence. Local verification and package results are in `TESTING.md`. Real remotes, host clicks, 44.1 kHz audio, on-screen text, long-idle / sleep resume, and cross-machine items are still verified under their own entries, and unfinished items are not written as passed. The ordinary simulated-key scan-code issue in Issue #12 is outside the scope of this release.
- The portable ZIP is unsigned. The built-in version, window, EXE resources, and download name are unified as `1.0.87`. Historical tags, attachments, and hashes were kept.

## [1.0.86] — 2026-10-01 (official release)

- At the user’s request, test sequence number 86 was promoted to an official release. The functional code is the same as `1.0.86-candidate.86`. The built-in version, window, EXE resources, and download name are unified as `1.0.86`. Publication continues to use `main` and the incrementing sequence; no additional product-update branch was added.
- The original WeType long-idle feedback machine had acceptance cancelled at the user’s request; its environment attribution came from user feedback. Other live-device items are not rewritten as passed. The existing full self-check was reused, with added verification of official version information, update recognition, the frozen program, basic usage flows, and the new package. Results are in `TESTING.md`.
- The official release uses an unsigned installer and includes `SHA256SUMS.txt`. Old and test-build tags, attachments, and hashes were kept as they were. Current attachment naming follows `VALIDATION-AND-DELIVERY.md`.

## [1.0.86-candidate.86] — 2026-10-01 (new Doubao version adaptation, public test build)

- Adapted the voice hook and normal-end interface of Doubao IME 0.9.1.22. Fixed new-version voice failing to appear, and a request being ignored when the session ended immediately after it started. The already-verified old-version adaptation and unknown-version rejection protections were kept.
- Includes the `.85` WeType long-idle fix for model B, and integrates B-model connection compatibility, WeType/Sogou toggle voice, Chatterfly, shortcut, and log improvements from earlier unpublished test packages.
- Local Doubao shortcut reading, the settings entry, hold/release, and toggle start / quick end passed. Full self-check, frozen program, settings window, exit, and package-check results are in `TESTING.md`. Physical remotes, on-screen text, long-idle / sleep resume, and cross-machine items still await live verification.
- This is an unsigned, portable GitHub test build. The official stable release remains `1.0.72`. Official users do not automatically receive candidate updates.

## [1.0.85-candidate.85] — 2026-09-29 (model B WeType long-idle fix, local test package pending live verification)

- Fixed the pre-check of the WeType voice shortcut being blocked for a long time by a leftover left-Win-down record in Raw Input. Only on that voice path, after a stable Windows-state recheck, is the stale occupancy cleared. Reject-and-send and key-up protections when a real key is held were kept.
- This version reuses the integrated features of `.84`. WeType recording after long idle on the failing machine, and conflicts with a physical keyboard, still need live verification. Automatic checks and local test-package results are in `TESTING.md`.

## [1.0.84-candidate.84] — 2026-09-29 (integrated local test package pending live verification)

- After the `.83` local test package, Chatterfly voice input was added in source: the same 「语音输入」 shortcut is captured manually, and the remote sends a hold or a short press according to the recording mode. Opening the mic must observe the voice overlay. Old custom configurations can still be read but cannot be newly selected.
- Integrated fixes for shortcut capture, key-code compatibility, log rotation, and transitional export of old backups, while keeping `.83`’s model-B fallback connection and the later WeType/Sogou toggle-voice fixes.
- A new `.84` local test ZIP was produced. The frozen program’s version, settings-window start and exit, and archive structure passed local checks. The `.83` local package still does not include the later changes above. Real remote voice and on-screen text still await acceptance. Concrete results are in the “1.0.84 本地测试包” section of `TESTING.md`.

## [1.0.83-candidate.83] — 2026-09-29 (model B fallback connection, local test package pending live verification)

- When the original connection succeeds, the original path is kept. Only on `ProcessNotRespondingError` is a verified standalone Gadget loaded into the selected device host, and the connection is authenticated with a local token. Host identity, listen-port ownership, and same-host devices are checked, and duplicate or unconfirmable loads are blocked. Key scripts and voice handling stay on the original path, and Bluetooth is not restarted.
- The local unsigned ZIP, frozen-program startup, and version check are complete. Concrete automatic verification and the targeted correction after the first test failure are in the “1.0.83 本地测试包” section of `TESTING.md`. The failing machine and real model-B keys and voice still await live verification. This version was not uploaded or published.

## [1.0.82-candidate.82] — 2026-09-29 (attach-helper diagnostics, local test package pending live verification)

- Attach diagnostics now distinguish complete, partial, not executable, and query failed. Placeholder results are no longer marked as success. The fixed “连接已关闭” error is recognized, and a bounded scan of the administrator helper’s actual component directory was added.
- During attach, Frida management/service helper observations, liveness, and exit codes are recorded read-only, covering both the management helper starting the service directly and the Windows service path. Incomplete samples are clearly marked. The internal receive protocol was incremented to 24.
- The `.81` ZIP does not include the source changes above. This version is for cross-machine retesting on a machine where attach failed. The remote attach mechanism was not changed, and a connection drop cannot be claimed as fixed. Local build and package-verification results are in `TESTING.md`.

## [1.0.81-candidate.81] — 2026-09-29 (local test package, pending live verification)

- Includes the attach diagnostics, log-scope, and integrity fixes recorded in the next section, plus the device-page 「打开日志位置」 entry. Remote model and attach decisions were not changed.
- The frozen build added an explicit packaging list for the attach-diagnostics module. Local program and ZIP, and live settings-window start and exit checks, passed. The previous `.80` ZIP does not include the fixes above. This version is for cross-machine retesting and has not been published yet.

## Previously unpackaged source changes — 2026-09-29 (log-read constraints and attach-failure evidence)

- Added liveness, system identity, privilege and load policy, and module snapshots of the same target process before and after attach, plus file identity of candidate attach components and read permission for the actual target token. Error classification, exception chains, and reasons why collection was impossible were kept. Candidate-file and permission checks do not pose as the actual load path or as the root cause of a user failure.
- Each system query has its own timeout, and completed results are saved promptly. Throttling, queuing, cancel-on-exit, and discard of invalid diagnostics are recorded. The internal receive protocol was incremented to 22. Key and voice attach rules reuse the existing implementation.
- Added a complete log-ZIP review entry on the development machine, and used an isolated native process to verify permission denial, component corruption, attach recovery, and process exit, retaining evidence through the existing pipe and export entries. The source version is still `.80`; the previously delivered `.80` ZIP does not include this section’s changes. The verification scope is in `CHECK-REMOTE-LOG-COVERAGE-001`.
- The log-review entry prefers to show this test’s candidate scope and complete related runs. Time, version, and device can be specified, and the historical index is expanded as needed. Scope inference, no match, and association ambiguity are clearly marked so old failures are not mixed in. This entry is for development and maintenance only.
- Audit correction: after a time is specified, same-round retries before and after it are included, and the widened scope is stated. Device association excludes records after the run started and old records from the previous program start. Attach evidence is collected on a separate thread, waiting at most 250/750 ms before and after attach. Timeouts and occupancy are recorded clearly, and the original attach error is still kept.
- Fixes after the complete log audit: device filtering keeps newer runs of unknown ownership. If rotation or a file change is found during export, a bounded retry is performed, and incompleteness is reported if it is still unstable. A last lost item in the diagnostic queue is written to disk at export time, and a lost state is no longer hidden by a later successful refresh.
- Next to 「导出日志」 on the device page, a same-styled 「打开日志位置」 was added, reusing the existing log directory. A prompt is shown if the directory has not been created or cannot be opened.

## [1.0.80-candidate.80] — 2026-09-28 (Google key-receive startup diagnostics, local test package, pending live verification)

- Records the concrete failure stage, exception type, and numeric error code when key listening starts. Fixed a startup exception being recorded again as a cleanup failure, and a real cleanup failure still returning success.
- Added driver-file fingerprints, complete hardware-model fragments, and the model/firmware properties Windows can provide. A system-query timeout keeps the completed portion. The existing `.79` test package does not include these changes. The underlying startup cause on the failing user’s machine still needs retesting to locate.
- Completed cache, download-state, system-symbol query, and instruction-validation logs inside driver identification, and recorded details of listener install, different wait timeouts, and exit cleanup. Diagnostic transport loss is counted explicitly and continues to be exported through the original entry. Normal model identification and key/voice attach conditions are unchanged. The `.80` local test ZIP already includes this round’s changes; real-device results are awaiting return.

## [1.0.79-candidate.79] — 2026-09-28 (model B voice interface and connection keep-alive, local test)

- Direct voice receive is identified from the interface the remote actually returns, and no longer requires model B and model A to use the same interface number.
- Establishes and keeps the voice connection for the selected remote, and completes cleanup on discovery, negotiation failure, and cancel.
- Added voice-connection and access-state logs, and corrected the count of direct voice notifications. The local test ZIP already includes the changes. One model-B user has confirmed that ordinary keys and WeType press-to-talk work; a startup failure on another computer is being investigated separately.

## [1.0.78-candidate.78] — 2026-09-28 (model B key fix and voice diagnostics, local test, pending live verification)

- Fixed two-byte key signals from a selected model B being rejected by an eight-byte format limit, and added support for its 14 known ordinary keys and the release report.
- Voice-service queries may wait 10 seconds. After an initial timeout or unreachability, ordinary-key activity on the selected remote can trigger one retry.
  Connection state, live/cached interface lists, elapsed time, and error logs were added, and continue to be exported through the original entry.
- This version is for model-B user retesting. Whether model-B voice works still awaits confirmation on a real device.

## [1.0.77-candidate.77] — 2026-09-28 (model B combined-diagnostics local test, pending real-device verification)

- For the first time, model A’s new Windows driver-address identification, the model-B driver-output diagnostics correction, and remote-receiver stop/abnormal-exit logs
  were placed in the same test version. Whether model B can receive ordinary keys and voice is still judged from the user’s real-device results.
- Compared with the already delivered `.75` and `.76` ZIPs, this version uses an independently incremented test number so the same version name does not correspond to different programs.

## Source-integration checkpoint — 2026-09-28

- Merged model A’s new Windows driver-address identification, the model-B driver-output diagnostics correction, and remote-receiver stop and abnormal-exit logs.
  Neither the existing `.75` nor the `.76` local test ZIP contains the combination of these three items. Physical-remote effects await a fresh live test.

## [1.0.76-candidate.76] — 2026-09-28 (model A key fix, local test)

- Fixed ordinary keys on Google model A being entirely misclassified as another device under some newer Windows HID drivers.
  A verified layout is selected from the exact digest of the driver file; other digests confirm the address location through matching Microsoft symbols and a complete constructor prefix.
- Old-driver compatibility, selected-device address filtering, and the press/release order were kept. Receive is stopped when the layout cannot be confirmed; the address location is not guessed.
  The voice path and key-mapping rules reuse .74. This version continues independently from .74 and is for model-A user retesting.

## Unpackaged correction — 2026-09-28

- Fixed a missed read in model-B diagnostics: when the driver copy call succeeds and the buffer length is 3, the buffer is read and counted. The incorrect length requirement on
  `IO_STATUS_BLOCK.Information` was removed. In the user’s `.75` log that value was always 0,
  so the old implementation never read the candidate buffer. The original automatic checks did not cover this live condition; coverage has now been added.
- This correction only improves diagnostics. It has not confirmed the model-B key source or resolved the voice-service query timeout, and does not mean model B is compatible.
  There is currently no new EXE or ZIP. The previously delivered `.75` test package still contains the old implementation. The verification record is
  `CHECK-REMOTE-COPY-075` in `TESTING.md`.

## [1.0.75-candidate.75] — 2026-09-28 (model B key-diagnostics test, pending real-device verification)

- Inside the HID host process of the already selected remote, added a read-only count of the driver-read location used by `vibe-mote`:
  calls, completion status, and the length field of the status block are recorded, and known reports such as direction keys, the confirm key, and release are counted when possible.
  The interpretation of the length field was later shown to be wrong; see the unpackaged correction above.
- That location may be mixed with other devices on the same host. The log is clearly marked “来源未归属”, and compatibility of model B cannot be claimed from the count alone.
  Raw reports are not saved, and the driver buffer is not modified. Existing key parsing, source filtering, and voice logic are unchanged.

## [1.0.74-candidate.74] — 2026-09-27 (local diagnostics test, pending real-device verification)

- Added bounded statistics on the shared HID receive path of the existing 0110 and model-B 011b: callbacks, selected-source matches, report-length distribution,
  length/format filtering, and read exceptions. A summary is emitted every two seconds, and the first read exception additionally keeps one snapshot.
- Completed records of ordinary-key reports, emitted events, client delivery, and detection-UI receipt, reusing the existing log switch and export entry.
  New logs contain only counts, lengths, and fixed reasons. Raw reports, device addresses, and audio content are not saved.
- Key parsing and model-admission conditions reuse .73. This package is for locating the exact stage where keys are not received, and does not claim the model-B compatibility issue is fixed.

## [1.0.73-candidate.73] — 2026-09-27 (local test, pending real-device verification)

- In addition to the existing `Dev_VID&0118d1_PID&9450_REV&0110`, remote key receive now also includes the user’s model B
  `Dev_VID&0218d1_PID&9450_REV&011b`. The unique HID source is still confirmed from the selected device identity.
- This package is for verifying model-B ordinary keys, voice, and recovery after idle. This project has no model-B live results yet, and this is not a public official release.

## [1.0.72] — 2026-09-24

- Adopted the 72nd candidate source as the official release. Keys, voice, and icons reuse the completed changes below.
- No mapping entry is provided for wheel up/down. Live remote tests of `PageUp` / `PageDown` in a high-privilege browser window have not passed, and that issue is not written as resolved.

## [1.0.72-candidate.72] — 2026-09-24

- Corrected Windows input for `PageUp` / `PageDown` mappings: they are sent with the physical page-key scan code and the extended-key flag.
  In `.71` physical-remote tests, an up-direction mapping already triggered and Windows accepted the simulated key, but the user saw
  the page did not scroll. The effect in the target program after this correction still awaits live verification.
- The application window, taskbar, and notification area now use the blue microphone icon already finalized by the maintainer and authorized for public distribution.
  The Windows program icon is generated from the same finalized SVG.
- At the user’s decision, the voice-page 「试输入／语音试说」 and the in-app input box were removed. The audio-channel check is still kept.
  Whether voice text appears on screen is now verified in the actual target program.

## [1.0.71-candidate.71] — 2026-09-24

- Continues the Xiaomi and remote key-mapping, voice, and UI improvements from the `.70` candidate.
  `.70` local logs confirmed multiple rounds of audio capture and end on both remotes, and the user confirmed that the UI and on-screen voice text were normal.
- Wheel up/down mappings were removed. Those two already-saved actions are executed as `PageUp` /
  `PageDown` in the new version, and the config file is rewritten only on the user’s next save. Page keys act on the current focus
  and cannot be guaranteed to defeat a particular program’s interception of simulated input. The real effect still awaits acceptance.

## [1.0.44] — 2026-09-14

- 2026-09-14 Updated the GitHub home-page usage notes: the administrator-privilege prompt was moved into usage limits, it is made explicit that a managed intranet
  environment may intercept privilege, virtual audio, key, and networking features, and the risk of game anti-cheat recognition was added. Illustrated configuration notes were added for the device
  page’s all-green status and for the correspondence among the voice program, the virtual microphone, and the hold shortcut.

- 2026-09-14 candidate.44 passed local acceptance and, under the project’s continuous sequence rule, was adopted as the first official release
  `1.0.44`. Official source, the download entry, and `v1.0.44` are unified. The release ZIP and checksum file were produced by the same
  Windows CI run. The historical ZIP, hashes, and records of candidate.44 are unchanged.

- 2026-09-14 The candidate.44 locally compiled ZIP was exported, incorporating candidate.43 navigation diagnostics and
  the later own-window receive fix, and compiling only the two privilege modules within the existing boundary. A test import path that was exposed only by the full-test
  entry was corrected. The full recheck, post-compile check, source consistency, and unzip-and-start checks passed.
  This package is only a local acceptance record from before the official release was adopted; see `CHECK-DESKTOP-037`.

- 2026-09-14 Fixed element-navigation receive in MoteDeck’s own window: a mapped action can enter the navigation queue directly,
  and the window keyboard events gained Qt receive so they do not depend entirely on the system hook. After accept, the key is not sent again. Long-press,
  key-up, and shortcut-capture priority were kept. The development-edition checkpoint awaits live verification. The WeType empty-scan issue has not been fixed, and this was not packaged.

- 2026-09-14 candidate.43 added targeted element-navigation diagnostics: after a navigation key enters listening, the handling
  branch, return value, and exception are completed, and scan-exclusion reasons are summarized by standard control type. Key, scan, and
  navigation rules were not changed. This round used the development edition to continue locating “MoteDeck’s own window does not move” and WeType scans being empty, and was not packaged.

- 2026-09-14 Fixed source-entry identification failing with two remotes on this machine: the key function is located directly from the Windows image import table,
  avoiding a misjudgment of “sources cannot be distinguished” when Frida returns an adjacent function slot, and entry-state logs were added.
  On-site read-only review and 106 checks passed. This was included in the candidate.42 local no-compile test ZIP, and the
  administrator-helper generation was raised to 13 so an already-installed old helper updates the key script. Real two-remote remapping still awaits acceptance.
  candidate.41 was found to have an incomplete upgrade path before delivery, was abandoned, and was not delivered.

- 2026-09-14 candidate.40 gathered the completed secondary-dialog / ordinary trial-input and element-navigation diagnostic logs,
  and closed out the earlier WeType active-refresh settings read and the user-configuration-flow changes. Doubao remote failing to invoke is temporarily listed as a known
  limitation; the input-environment check is not forcibly bypassed. WeType remote automatic on-screen text and element-navigation failures still await manual verification.
  An unsigned local no-compile test ZIP was produced. The live frozen entry and packaging checks passed. A follow-up review of the Doubao
  new-machine process miss fix found no new regression. Delivery results are in `CHECK-DESKTOP-034`.

- 2026-09-14 The candidate.39 local no-compile test ZIP was produced, incorporating IME-window, microphone
  usage-history, clipboard-source, paste-candidate-key, voice-state, and audio-test service-recovery records.
  The live frozen program, Qt, helper, source/QML, and ZIP checks passed. WeType and Doubao remote issues still await
  location from live-device logs; see `CHECK-DESKTOP-033`.

- 2026-09-13 The candidate.38 local no-compile test ZIP was produced, including process-privilege, focus,
  clipboard-sequence diagnostics, and the 「导出日志」 entry. The live frozen program, Qt, helper, related source/QML, and
  ZIP checks passed. Physical effects such as remote input and two remotes still await live verification; see `CHECK-DESKTOP-032`.

- 2026-09-13 The former 「日志目录」 link was changed to 「导出日志」. After a save location is chosen, a ZIP is generated in the background,
  containing existing logs, rotated backups, and diagnostic reports; it does not include configuration or recordings. Prompts are provided for empty logs, partial reads,
  and a save failure. Original logs are kept. Related checks passed; see `CHECK-LOG-EXPORT-001`.
  This has entered the candidate.38 local test package.

- 2026-09-13 Existing diagnostic logs now add each program’s actual privileges, the clipboard-change sequence, and a 10-second focus observation after voice ends.
  The timed receive entry reuses the same collection. Clipboard contents are not read, and no option was added.
  The provider label on the Sogou voice-start record was corrected. Affected checks passed. Remote toasts and on-screen text still await live verification.
  This has entered the candidate.38 local test package; see `CHECK-SUBMISSION-LOG-001`.

- 2026-09-13 The candidate.37 local no-compile test ZIP was produced, including the device-instance identity-read fix
  and generic program / timed-receive diagnostics. The live frozen program and ZIP checks passed. Physical effects still await live verification.
  Source and delivery evidence are in `CHECK-DESKTOP-031`. Old packages and historical records were kept.

- 2026-09-13 Fixed two-remote source identity reading the wrong registry level: the instance-root ContainerID is taken from the already-verified device’s parameter handle,
  and only a registered and currently selected device continues to be received. 112 related checks
  passed. Two-remote live devices and upgrades still await testing; see `CHECK-HID-SOURCE-003`.

- 2026-09-13 The candidate.36 local no-compile test ZIP was produced, including this log enhancement and
  the actual names of unsupported devices. Frozen-program and ZIP checks passed. Two-remote and intermittent voice failures still await
  location on a live machine; see `CHECK-DESKTOP-030`. The earlier batch’s “ZIP not updated” is a historical status.

- 2026-09-13 Generic logs now add the foreground program filename and window/focus and keyboard-layout changes. Voice shortcuts
  record the request and the native-call result for each key. A timed read-only receive entry that does not start the service was added. UU is not constrained.
  Send / IME / device behavior was not changed, and receiving a key is not written as voice success. Source checks passed.
  The existing .36 ZIP was not updated; see `CHECK-PROGRAM-LOG-001`.

- 2026-09-13 Completed device-source and voice-failure logs: the actual key-script identity, the device-identity read level,
  right-Alt press/release confirmation, and the foreground thread. After existing diagnostic logs are turned on, reports from before and after a failure are saved automatically with a cap,
  and can still be reported after a service restart. No new operation was added, and device selection was not relaxed. Two-remote and intermittent voice failures still await
  location; see `CHECK-DIAGNOSTIC-001`.

- 2026-09-13 The candidate.35 unsigned local test ZIP was produced, including the actual two-remote call entry,
  the Doubao running-process miss, and the device-dropdown name fix. Python source was packaged directly, without running Cython.
  Live main-program/helper self-checks, frozen-code and QML consistency, and ZIP verification passed. Physical effects await testing.
  See `CHECK-DESKTOP-029`. “ZIP not updated” below is kept as the historical status of the corresponding source batch.

- 2026-09-13 Per the user’s confirmation, unsupported Bluetooth devices now show their actual name and are labeled “暂不支持”.
  A short number is shown only when the name is missing. List names are displayed as plain text. The addable range, device selection,
  and config format were not changed. Related scan and live QML checks passed. The existing .35 ZIP was not updated; see
  `CHECK-DEVICE-LABEL-001`.

- 2026-09-13 Fixed the source-identification entry when two remotes share a driver process: the source is taken from the host’s actual import slot,
  covering system-forwarding and compatibility entries. “Receive only a registered and currently selected device” and rejecting an unknown source were kept.
  112 related checks passed. Two-remote physical effects await live verification. The UI, configuration, and the existing candidate.34 ZIP
  were all unchanged; see `CHECK-HID-SOURCE-002`.

- 2026-09-13 Fixed Doubao being missed by the voice component while it was already running: Windows process enumeration is now used to find the service,
  and the original module and version checks continue to run. Diagnostic tools uniformly reuse the official invoke-preparation flow. The related 85 checks
  passed. Live toasts and audio on the test machine still await testing. The existing ZIP was not updated; see `CHECK-DOUBAO-DISCOVERY-001`.

- 2026-09-13 Fixed candidate.34 showing an internal object name after the device dropdown was expanded: popup items read the device name from the display role,
  and an empty list states that a device should be added first. The device and voice pages now clearly prompt to restart the computer
  and reopen the program when migration of an old component is blocked. The original buttons, steps, and device-selection rules were kept, and the underlying migration policy was not changed.
  Live QML regression passed. The source is a checkpoint pending live verification. The original test ZIP was not updated; see `CHECK-DEVICE-SELECT-002`.

- 2026-09-13 00:40 The candidate.34 unsigned local test ZIP was produced, including concrete remote selection,
  shared-host key-source identification, and already-present configuration fixes in the current workspace. Python source was packaged directly, without running Cython.
  Main-program and key-helper self-checks and ZIP content verification passed. Frozen code at both ends matches the source. Two remotes still await live verification.
  See `CHECK-DESKTOP-028`. “No new package built” below only describes the corresponding source batch. The old package was kept.

- 2026-09-13 Source added physical key-source identification inside a shared driver process: only a registered and selected device is handled,
  and other sources cannot preempt a candidate or enter raw key diagnostics. When the source is unknown, the connection is kept and a clear prompt is shown; restart is not looped.
  Helper generation 12, source-capability version 1. The single-device compatibility path and the old-component safe-migration restriction were kept. No UI
  operation was added. Isolated and live QML checks passed. Two-remote live devices are a checkpoint pending live verification; see `CHECK-HID-SOURCE-001`.
  No new package was built. The existing candidate.33 does not include this item or the previous round’s device-selection feature.

- 2026-09-12 Source added selection by a specific remote: the main page does not gain a row; the first row of the device page opens the management dialog.
  Keys, detection, voice, and reconnect all use the selected device. Switching first stops the old input. Removal does not delete the Windows pairing.
  An old configuration keeps its mappings but must be selected the first time. An unsupported model cannot be enabled. When the driver process is shared, it is clearly stated that the source cannot yet
  be distinguished, and the user is no longer repeatedly asked to press a direction key or uniformly required to restart the computer. The fixed helper generation was raised to 11. The selected device digest is read-only and strictly
  validated. Exclusive-host protection is unchanged. Automatic checks passed. Physical devices are a checkpoint pending live verification;
  see `CHECK-DEVICE-SELECT-001`. No new package was built. The existing candidate.33 does not include this change.

- 2026-09-12 The key runtime component supports protected-script hot reload, and an empty-data loop after disconnect was fixed. Helper generation 10
  reloads an old RC003 driver instance on its own when the safety conditions are met, and resumes receiving keys after the new host is confirmed. When an exclusive
  online device cannot be confirmed, or reload fails, the restart prompt is kept, and system processes are not force-killed. Automatic checks passed. Live devices await testing;
  see `CHECK-HID-RELOAD-001`. Restarting the computer is no longer a mandatory first step when upgrading to a new version.

- 2026-09-12 20:31 The candidate.33 unsigned local test package containing the fixes above was produced. The old package was kept.
  Both the frozen main program and the helper were verified to match the fix code. Basic self-checks passed. Physical devices still await user verification.
  Source and checksums are in `CHECK-DESKTOP-027`.

- 2026-09-12 14:25 The `candidate.32` unprotected local test ZIP was produced, incorporating the old key-helper upgrade,
  configuration-flow fixes, and other latest changes then in the workspace. It was packaged directly from Python source, without running Cython.
  Artifact self-check and ZIP verification passed. Manual testing is pending; see `CHECK-DESKTOP-026`. “Not yet packaged”
  below only describes the corresponding original fix batch. The old `candidate.31` package was not rewritten.

- 2026-09-12 Configuration-flow audit fixes: after the output endpoint is changed at runtime, the existing 「重启服务」 entry is kept. A missing voice
  shortcut no longer blocks automatic save of ordinary mappings or restore-defaults. The voice program starts in the background so it does not block the settings window.
  The audio-install guidance was changed to the actual button name, and module-import and documentation/public-boundary check gaps were corrected. The full automatic check
  passed. Real devices remain a checkpoint pending live verification (`CHECK-CONFIG-FLOW-001`). Existing test packages were not updated.

- 2026-09-12 Source fixed a missed upgrade of the old key helper: the helper generation was raised to 9 so a generation-8
  helper that still carries protocol 3 enters the existing update-authorization flow. When the runtime component version does not match, the 「请重启电脑」 prompt is kept, receive is restored after the new device
  host is awaited, and the user is no longer repeatedly told to press a direction key. The two-page prompts and the isolated recovery flow have been verified. Cross-machine upgrade remains a
  checkpoint pending live verification (`CHECK-HID-UPGRADE-001`). The existing `candidate.31` ZIP does not include this fix.

2026-09-12 The `candidate.31` unprotected local test ZIP was produced, including the then-workspace HID early intercept,
diagnostics and voice fixes, and the uncommitted change that WeType actively refreshes and reads settings. Cython was skipped, and it was packaged directly from Python
source. Source, check results, and hashes are in `CHECK-DESKTOP-025` in `TESTING.md`. Real devices await live verification.

Status check: 2026-09-13. The source version value is `0.2.0-candidate.34`. The 2026-09-10
`candidate.30` local test-package check only proves the content at that time, and does not include source changes added afterward.
On 2026-09-11 this machine passed the app-switcher repeat, direction-skip, and menu double-trigger fixes: HID protocol 4
handles usage before Windows copies the original report, and no longer depends on the arrival order of the downstream direction hook.
Failure logs now include cause breakdown and a version fingerprint. Reload live testing is still unfinished, and cross-machine and reconnect results cannot inherit this machine’s results.
The original batch of the fixes above did not produce a new package or a release. The concrete scope is in `CHECK-HID-COPY-001` and `CHECK-HID-LOG-001`.
Current source has already merged automatic shortcut reading and capture fallback for the three IMEs, WeType real mic-open confirmation, voice under-release retry,
real running state, and withdrawal of the `Win+H` product entry. The live results of `candidate.21`
remain valid: after start, the Sogou window no longer stays resident on its own, and the remote voice key can invoke on press and retract on release.
The `candidate.30` local package is the test entry for that batch and does not represent the current development edition. The notification area and real-device flows are still accepted under their corresponding batches.
Some historical live-device paths passed.
HID lost-connection release-compensation, single-process lifetime, old-version safe upgrade, no-UAC logon autostart, and
the pre-authorized helper flow still await live retesting of artifacts that correspond to the current source.
Historical tests already confirmed that 13 physical keys can be recognized, ordinary mappings can be executed, and that while the microphone button is held there is
valid voice data and visible recognized text, and that date-time leakage, detection preemption, settings hot-reload,
short-audio reordering, and key-up release issues were resolved. After the last isolated-protocol probe completed negotiation, no physical
`START_SEARCH` was received, and an ordinary button could only invoke the host and could not make the remote pass audio. On that basis the user decided to formally
remove user-selectable toggle-style voice and voice on keys other than the microphone button: the product now only supports press-to-talk on the physical microphone button. An old configuration
is not automatically changed into a different physical operation. The generic “trigger once more after release” has been withdrawn. WeType and Doubao IME first
activate their own IME, then send the currently saved hold-style shortcut. The settings page can read WeType’s hidden status-bar tip and the current value in Doubao’s
user configuration; if the read fails, manual capture is still available. The original IME is not automatically switched back at present.
Custom combos also no longer
repeat on the long-press timer. This section must not be broadened into a statement that the current candidate has completed live acceptance.

Maintenance evidence and acceptance entries are in
`MAINTENANCE.md`,
`bugs/BUG-001-audio-endpoint.md`, `bugs/BUG-002-hid-tap-readiness.md`
, `bugs/BUG-003-duplicate-bridge-dialog.md`,
`bugs/BUG-004-background-bridge-tray.md`,
`bugs/BUG-005-toggle-continuous-voice.md`,
`bugs/BUG-006-live-bridge-key-detection.md`,
`bugs/BUG-007-duplicate-winrt-ble-candidates.md`,
`bugs/BUG-008-toggle-multi-source-gesture.md`,
`bugs/BUG-009-f5-hook-release-race.md`,
`bugs/BUG-010-live-voice-settings-reload.md`,
`bugs/BUG-011-mic-key-detection-voice-race.md`,
`bugs/BUG-012-toggle-reopen-before-physical-release.md`,
`bugs/BUG-013-key-detection-claim-race.md`,
`bugs/BUG-014-toggle-reopen-f5-echo.md`,
`bugs/BUG-015-sogou-codex-text-commit.md`,
`bugs/BUG-016-audio-stop-overtakes-audio.md`,
`bugs/BUG-017-toggle-firmware-audio-boundary.md`,
`bugs/Alt键锁死问题.md`,
`bugs/BUG-019-stale-candidate-probe-hangs-instance.md`,
BUG-020,
`bugs/BUG-021-hold-only-voice-product-boundary.md`,
`bugs/BUG-022-custom-combo-hold-repeat.md`,
`bugs/BUG-023-host-voice-release-finish.md`,
`bugs/BUG-024-settings-edit-state-and-stale-hold-config.md`,
`bugs/BUG-025-bridge-startup-readiness-warning.md`,
`bugs/BUG-026-bridge-liveness-and-first-key-readiness.md`, and `TESTING.md`.

### 2026-09-10 candidate.30 unprotected quick test package

- The latest IME keep-alive and Doubao probe changes entered a local test package. For this user-testing need, Cython
  source protection was skipped, and PyInstaller froze directly from the current Python source. This is not an official candidate or release package.
- Corrected PyInstaller’s isolation of the build-environment `PATH`: in addition to the existing external `icuuc.dll`, external
  `icuinXX.dll` and `icudtXX.dll` are also excluded. The `icudt78.dll` previously collected by mistake in `candidate.29`
  came from the local Poppler toolchain and is not a runtime dependency of the program.
- Targeted IME and app-wiring tests, ICU packaging-rule tests, and 23 version/user-documentation contracts passed. The frozen
  main program `--dry-run`, HID helper `--self-check`, and Qt runtime check passed. The package contains no ICU DLL.
- The unsigned local test package is `MoteDeck便携测试包-candidate.30-未保护.zip`, size
  149,098,226 bytes, SHA-256
  `A57194F4AD01CDD4CEE4B10C8EDF94C9768949DA299E4235123F0C87246FE22E`. The main EXE inside the package
  has SHA-256 `A9F4D955B4D1F898BEA720EFB3C53C45847D9673EC0DC51A3AED2115664DCD4B`.
  The ZIP has a single top-level directory `RemoteMicRC003-0.2.0-candidate.30`, with 2123 files in total.

### 2026-09-10 WeType long-press tolerance and Doubao device-layer probe

- When WeType session-level activation or a query fails, the user-saved shortcut is still sent. Mic-open confirmation was changed to
  a 2, 3, 5 second recovery ladder. If every confirmation fails, only the diagnostic result is recorded. The shortcut is no longer force-released,
  RC003 audio is no longer closed, and forwarding is no longer stopped while the physical microphone button is still held. A normal release continues to own complete teardown.
- An independent Doubao Interception right-Alt probe was added. It matches only the RC003 keyboard device, enumerates read-only by default, and sends a paired
  key only when `--send` is passed explicitly. It does not enter the program runtime path, and does not install a driver or change configuration.
- 68 targeted IME-control and app-wiring tests passed, 1 was skipped by platform condition, and Python syntax and diff-format
  checks passed. After the local machine loaded Axonkey’s Interception DLL it could not create a driver context, so the Doubao
  test key was not sent. WeType and Doubao real input and on-screen text are all checkpoints pending live verification. This round did not build, package, or publish.

### 2026-09-10 candidate.29 user-feedback-fix portable test package

- On top of `candidate.28`, this package incorporates: WeType no longer wrongly reconnects when mic-open is unconfirmed, an empty manual shortcut falls back to automatic reading,
  Sogou start no longer invokes the voice window early, and Doubao shortcut reading extracts the real call contract from the currently verified version.
- The first complete build correctly intercepted a leftover `candidate.28` example filename in the install notes. After it was corrected to
  `candidate.29`, the version-consistency item and the complete build passed. The final complete unittest had 2670 passed and 7 skipped by
  environment. Compiled-state privilege modules had 136 passed and 1 skipped. Public-boundary, third-party notices, Cython,
  PyInstaller, frozen main program, HID helper, and Qt runtime checks all passed.
- The source is commit `36adc93` plus a one-line install-notes correction at build time. The build input was 220 files, source fingerprint
  SHA-256 `11F379FBAD35429AFC1D9F520C8A24401C5739136D20D8DF6657000CB7975A8C`.
  The build-artifact fingerprint is `6C7A4B468A8003B4A1C5B56BA381C61D4080E697D0ED24D98D153B3050CD28A6`.
- The unsigned local test package is `MoteDeck便携测试包-candidate.29.zip`, size 163,169,293 bytes,
  SHA-256 `5E4EA6A3D602626960D5C59F53697F3553EB126F8AF3EB0AA327778E5C9E9A4A`.
  The main EXE inside the package has SHA-256 `90E9CB2F49ECB6C9B5E38EA53E8BB077300CE718416A3627F0463D10A2FBB7E9`,
  and the internal HID helper is `FC9B4FFD26EDB3BBFE539602F9BDC350DB859841A2F1F9D85466EB86CA19BBE0`.
  The ZIP has a single top-level directory `RemoteMicRC003-0.2.0-candidate.29`, with 2126 files, and the in-package version is correct.
  A real RC003, Sogou, WeType, Doubao, and a remote window still await manual live verification.

### 2026-09-10 candidate.28 user-feedback-fix checkpoint

- Logs confirmed that `candidate.28` wrongly escalated a voice failure into a Bluetooth reconnect after WeType mic-open was unconfirmed. It now only closes
  this voice session, releases the shortcut, and forbids further forwarding, and no longer reconnects for that reason. The logs also contain non-zero PCM, so the fault is not in
  the remote’s audio-capture chain.
- An empty `{"hold":"","source":"manual"}` previously still had the highest priority, and after automatic reading failed it again triggered
  empty-shortcut validation. An empty value now automatically falls back to the default source. Even if automatic reading fails, a “已选择、待录入”
  state can still be saved. A legal manual value still takes priority and cannot be overwritten by ordinary automatic reading. The UI clearly shows “自动识别” or “手动录入”.
- Sogou `--auto-launch` and the visible-window check were removed. Before a real press, the Sogou process is only briefly confirmed. On failure, the
  shortcut and `MIC_OPEN` are not sent, so warmup does not produce a free-talk window with no matching release.
- Doubao ordinary synthesized keys are rejected by its own low-level keyboard callback. For a verified `ImeService.exe` version only, the
  MoteDeck-specific marked edge is now handled inside that callback. An unknown version fails closed immediately. After an IME STA timeout, the task
  checks for cancel immediately after every switch and restores the original IME, and cannot continue a late switch.
- The current source compile, isolated `--dry-run`, press/release/compensation-release/exit-cleanup 327 cases, and settings-page, QML,
  shortcut-reading and program-management 482 cases all passed, with 1 skipped by platform. No new package was built. Status is a checkpoint pending live verification.

### 2026-09-10 candidate.28 current-changes portable test package

- This package includes, after `candidate.27`, automatic shortcut reading and capture fallback for the three IMEs, WeType real mic-open confirmation,
  voice under-release retry, real running state, withdrawal of the `Win+H` product entry, automatic save of key mappings, and the direction-key and element-navigation
  corrections already included in the build input from the current worktree.
- The complete `build/build-candidate.ps1` entry passed: the public-boundary scan covered 463 files, the complete unittest
  had 2663 passed and 7 skipped by environment, and compiled-state privilege modules had 136 passed and 1 skipped. Third-party notices, Cython,
  PyInstaller, frozen main program, HID helper, and Qt runtime checks all passed.
- The source is commit `551f5b7` plus the uncommitted worktree at build time. The build input was 220 files, source fingerprint SHA-256
  `E07A8BE26D66567A0DCFF943CE380C6351AD08FC65804523B52D0670AA07E64B`. The build-artifact fingerprint is
  `967E0E1113F86DBFDFB419BB9D73BFCE32116901E3BFE727D1F8990CEDE94388`.
- The unsigned local test package is `MoteDeck便携测试包-candidate.28.zip`, size 163,166,392 bytes,
  SHA-256 `F02F1010FA55AB12DDC1B42BFBB8ADCDB49D4FE6C1F48981DF50E62C3802AF80`.
  The main EXE inside the package has SHA-256 `00F9C676A68AE0E440A498280FCA4775483F4A691E12D48F045C21EDD875B6D4`,
  and the internal HID helper is `3283BFF3E3CBA2450DC497CA66343832E575E58F34B095F57B7FE1AE41CC6D4C`.
  The ZIP has a single top-level directory `RemoteMicRC003-0.2.0-candidate.28`, 2126 files, and the in-package version is
  `0.2.0-candidate.28`. A real RC003, on-screen text for the three IMEs, direction keys, and the automatic-save flow still await manual live verification.

### 2026-09-09 Complete fix for invoking the three IMEs, real status, and teardown

- Sogou, WeType, and Doubao each automatically read their own hold-style shortcut, and all keep the ordinary white 「录入」 button.
  A manually captured value takes priority. The IME’s current value overwrites it only when the user actively refreshes and the read succeeds. The config schema
  was raised to 13, recording default, automatic, and manual sources. An explicitly emptied manual value is not pushed back by the default.
- At runtime, WeType and Doubao dynamically identify the corresponding TSF profile from the system’s installed IME list. An independent STA operation that times out
  is cancelled and the thread is waited on for teardown, so a late background switch cannot happen after this turn has already failed. After the WeType key is sent, the microphone
  `LastUsedTimeStart` is read. If the first confirmation fails, the IME is only cycled and the key is resent once; if it is still unconfirmed, the key is released, forwarding is stopped,
  and 「语音程序未响应，程序已禁止开麦」 is shown.
- Sogou confirms the target window before sending the shortcut. On failure, the shortcut is not sent and the mic-open command is not sent. After Sogou and a custom program
  start, the real process is confirmed only within a short deadline, with no continuous polling. 「正在接收」 is no longer shown without a real first PCM frame.
  An `AudioStarted` initialization failure fully rolls back the session state.
- The Windows voice-input / `Win+H` product entry and diagnostic item were removed, and old configurations migrate to “不管理”. The settings page removed
  unprovable statuses such as 「气泡已打开」 and 「上次正常」, keeping only configuration, real mic-open, real PCM, and explicit failure.
  The refresh icon was moved to the end of the input box, and 640/720 compact windows still keep a usable input width. Doubao right Alt is no longer
  intercepted by mistake by the WeType-specific physicalized path.
- When voice-key release fails, a single backoff timer continues compensation releases, and an old under-release is cleaned up before a new session starts. A normal disconnect, stop,
  and full exit continue to compensate the release. Cleanup cannot be guaranteed if the main program is force-killed, and that remains a very-low-probability known risk.
  No external watchdog was added in this round. The final complete unittest had 2663 passed and 7 skipped by environment, with no resource-leak
  warnings at the end. The public-boundary scan of 463 files and the diff-format check passed. This round did not build, package, or publish. Status is
  a checkpoint pending live verification.

### 2026-09-09 Automatic save of key mappings

- The standalone 「保存映射」 button was removed from the 「按键」 page. After 「完成」 is clicked in the edit dialog, the primary action, double-click,
  long-press, and note are saved automatically. 「恢复内置默认」 also saves immediately after confirmation, consistent with the existing automatic-save behavior on the voice page.
- Multiple changes from the same edit dialog are merged into one atomic write. Save is deferred while bridge startup, endpoint pre-check, a driver operation,
  an audio test, or a voice-shortcut write is occupying the path. Further edits during a save invalidate the old candidate and save the latest
  revision as a follow-up. A write failure keeps the UI changes and shows 「重试保存」 at the bottom.
- A normal exit that encounters mappings waiting to be saved saves first and then exits. When an edit draft is unfinished, other settings are unsaved, or automatic save fails,
  the save, discard, and cancel exits are still kept. The affected scope had 684 passed and 1 skipped by platform condition. This round did not build or
  package. Real RC003 edit, reopen, and exit flows remain a checkpoint pending live verification.

### 2026-09-09 Single-ownership of task-switcher and element-navigation direction

- `candidate.27` logs confirmed that the task switcher skipping two slots at a time was not a remote repeat or long-press typematic, but the same original Windows direction key
  arriving late and executing again after the software direction mapping. Element navigation’s exact-edge deduplication was already in the right direction,
  but it only took effect while navigation was on.
- Current source moved RC003 direction-edge ownership onto the process’s existing low-level keyboard hook, matching exactly on virtual key, scan code, extended
  flag, and press/release, and covering typematic repeats of the same hold. When a complete device release arrives earlier than the original Windows edge,
  the unmatched press is still kept briefly. The corresponding release is swallowed only if the hook actually swallowed the press, so a reversed out-of-order event cannot stick a key.
  Software-injected direction and an unregistered ordinary computer keyboard are unaffected. The original element-navigation logic is kept as a fallback when the global hook is unavailable.
- The related 617 automatic checks passed, with 1 skipped by environment. No new test package has been built yet. Real task switching and element
  navigation still await RC003 live verification. `candidate.27` cannot be used as evidence that this item passed.

### 2026-09-09 Unified settings-page status prompts

- Yellow or red status on the device, keys, and voice pages now states the next button or action directly. The standing prompt at the bottom of the window tells
  the user to follow the status text until the related item turns green. 「实际说话」 clearly prompts to open the device, recapture, recheck,
  start the program, or try speaking a sentence, instead of only showing a generic pending status.
- The bridge running-state protocol was upgraded to schema 3, adding “正在连接” and “连接失败等待重试”, and remains compatible with
  reading schema 1/2. On connection failure the device page shows “点击‘重新连接’”, and the voice page guides the user to open the device page to handle it,
  instead of wrongly prompting the user to press a direction key repeatedly.
- Of 324 items in the affected scope, only one old key-detection copy assertion remained during the run; after it was updated, the single-item retest passed. The status matrix on Basic and
  FluentWinUI3, and compact window layouts including 640×480 and 720×560, all passed. Nothing was built or packaged.
  The new copy and a real RC003 connection-failure scenario remain a checkpoint pending live verification.

### 2026-09-09 Automatic reading of Doubao IME and WeType shortcuts

- The 「语音程序」 dropdown gained 「豆包输入法」. The program automatically
  identifies Doubao from the running process, uninstall registration, and the standard install directory, and provides its own settings entry. Doubao is adapted by MoteDeck directly, is not managed by Windows, and is not started as an ordinary
  program with the remote service.
- Doubao reads the hold-style shortcut from `voice.voiceLongPressShortcut` in `%APPDATA%\DoubaoIme\conf\config.json`.
  WeType reads the current hold-style shortcut from the hidden
  `wetype.statusbar.window` accessibility-button tip. A failed read keeps the last value and
  the manual-capture fallback, and does not rewrite either IME’s private configuration.
- A 28-pixel refresh icon was added to the right of the voice-key input boxes for Sogou, WeType, and Doubao, and the input boxes were shortened accordingly. A successful refresh
  is saved immediately and takes effect from the next voice session. The button is disabled during capture, save, speaking, or teardown, and a background slot also refuses
  to run. No automatic refresh was added when the window is reactivated.
- A local read-only check confirmed that Doubao install and running state were identified, and that the settings entry is
  `bootstrap\SettingsLauncher.exe` in the install directory. The current Doubao read is right Alt, and the WeType read is left Ctrl + left Shift + F9.
- Follow-up self-checks directly verify `ToBindingModifierFlags` in the Doubao settings assembly, complete the real encodings of left/right Ctrl, Alt, Shift, and
  Win, and reject a configuration that cannot be recognized or whose left/right mark is inconsistent with the base mark. Refresh resynchronizes running state both before it starts reading and before it prepares
  to save. This refresh is abandoned, and the icon is shown as unavailable, when the state cannot be confirmed or a save, capture, speaking, or teardown is in progress.
- The widened affected scope ran 960 cases in total, with 959 passed and 1 skipped by platform. The local live configuration can still read Doubao right Alt
  and WeType left Ctrl + left Shift + F9. Source compile and worktree/index diff-format checks passed.
  Current source has not yet built a new test package. Real RC003 on-screen text and no leftover keys still await live verification.

### 2026-09-09 candidate.27 WeType and element-navigation correction test package

- After `candidate.26`, this package incorporates WeType independent STA activation and the fixed hold-style
  `Ctrl+Win`, RC003 direction-edge ownership deduplication, element-navigation whole-window large-container filtering, and a first-move follow-up scan.
- The first build was blocked before compile by the public-boundary scan: the new external reference had already been formally written into
  `ATTRIBUTION.md`, but the scanner still treated that attribution file as ordinary source. It is now strictly limited so that only
  `ATTRIBUTION.md` may keep the accurate external repository name, and other files only link to the attribution record.
- The sole complete entry `build/build-candidate.ps1` passed: unittest 2593 passed, 7 skipped by
  environment. Public-boundary, third-party notices, resource-release, Cython compiled-state privilege tests, PyInstaller,
  frozen main program, administrator HID helper, and Qt runtime checks all passed.
- The source is commit `551f5b7` plus the uncommitted worktree at build time. The build input was 220 files, source fingerprint
  SHA-256 `CEB6F713D16DD10C8F9B99F4DBA31CD77EFD3B6C531298536D55F668846A5A48`.
  The build-artifact fingerprint is `11E602F9565203D3A5EC0515BD591A21793E0BC583C9BB92E1592CECD819C70C`.
- The unsigned local test package is `MoteDeck便携测试包-candidate.27.zip`, size 163,138,943 bytes,
  SHA-256 `29CA9D25DABE811AB03F1DE4B6D259DBF9229FE0DAA617A9BA8B0DE56E8141EB`.
  Both the in-package version and the only top-level directory are `0.2.0-candidate.27`, with 2126 files. A real RC003,
  WeType local/remote voice, direction tap/repeat/long-press, and entering a large container still await manual live verification.

### 2026-09-09 WeType hold-style shortcut invoke correction

- `candidate.26` user logs confirmed: in a local ordinary input box, WeType voice opened all 4 times; in a remote window
  `Qt51512QWindowIcon`, all 8 times failed because the WeType status-bar button was hidden, after which the program actively forbade mic-open.
  The old implementation actually looked up `wetype.statusbar.window` and posted a mouse message to a fixed coordinate; it was not WeType’s underlying voice interface.
- After comparison with the GPL Windows reference implementation already recorded in [`ATTRIBUTION.md`](ATTRIBUTION.md), the WeType runtime entry was changed to independent STA session-level activation
  of WeType. If it is already the WeType IME, it continues immediately; a cold switch waits 50 milliseconds. When `CoInitializeEx` fails, TSF is no longer
  called in the wrong MTA apartment.
- WeType defaults to left `Ctrl+Win`, and the settings page restored hold-style shortcut capture. MoteDeck only saves its own combo
  and does not read or rewrite WeType’s private configuration; the user must keep both sides consistent. At runtime the currently saved combo is sent edge by edge,
  and release frees the keys actually pressed in the same session.
- `SendInput` success is enough to let audio continue; status-bar or toast visibility is no longer a mic-open condition. A partial send, a send exception,
  disconnect, stop, and exit continue to roll back, compensate the release, and retry cleanup. Other voice programs and ordinary key mappings are unchanged. Current
  source does not automatically switch back to the original IME, and no new candidate was built or packaged.

### 2026-09-08 TV-key retained app switching

- The 「应用切换」 action was changed from `Alt+Tab` to `Ctrl+Alt+Tab`. The TV default mapping and other keys that choose this semantic
  action open and retain the Windows task switcher. A direction key can then be used to select, and the confirm key enters,
  without depending on Alt remaining held.
- The configuration is still saved as the original `app_switcher` semantic action. The config format and existing mappings were not changed. Exception compensation-release now
  also covers Ctrl, Alt, and Tab. The related 146 targeted tests passed. Real RC003 and UU remote operation still await live verification.

### 2026-09-08 candidate.26 today’s changes and portable test package

- On top of `candidate.25`, this package incorporates manual entry of Win system shortcuts, front-loaded validation of a key-edit draft,
  restore of a hidden window after it is opened again, withdrawal of physical combo mappings on the remote, globally removing administrator key
  permission across multiple portable versions, and the device-page “请按方向键 / 已连接” status correction.
- The first complete-build run found two stale test contracts from features added today: a tooltip test read visibility only after the mouse moved away, and a key-detection
  copy test both required and forbade the old conditional expression. Only the test sampling and assertions were corrected;
  actual UI behavior was not changed.
- The sole complete entry `build/build-candidate.ps1` passed: unittest 2577 passed, 7 skipped by environment.
  Public-boundary, third-party notices, resource-release, Cython compiled-state privilege tests, PyInstaller, frozen main program,
  administrator HID helper, and Qt runtime checks all passed.
- The source commit is `1ebb6c2`. The build input was 220 files, source fingerprint SHA-256
  `7BA887706441BAA52E4287A3B56D9D620C60A001D9B9308C3C5967637DF23EBF`. The build-artifact
  fingerprint is `9002AFB2637BB4C8B9AA5C8E3A6906DA6AD9A9D8B87BF589DD768BFE5BADF913`.
- The unsigned local test package is `MoteDeck便携测试包-candidate.26.zip`, size 163,141,318 bytes,
  SHA-256 `76681D29EB4A771D5BC768C41F0BD86CA2B9B75C138072C50394BFC62B4661DB`.
  Both the in-package version and the only top-level directory are `0.2.0-candidate.26`, with 2126 files. A real RC003,
  system shortcuts, permission removal, sleep/wake, WeType recognition, and on-screen text still await manual live verification.

### 2026-09-08 Device page clearly distinguishes service connected from remote waiting to wake

- Fixed the device page showing a remote waiting to wake as “检查中” for a long time, and showing an already-connected remote service as
  “确认中”. “确认中” has no independent check process. When the service is already connected, 「已连接」 is now shown directly.
- While the HID key channel is waiting for the remote to reappear or for the first input, key receive now shows “请按方向键”. “检查中” or “连接中” is shown only when
  the program is actually starting, reconnecting, repairing, or restoring the channel.
- This round only corrected status interpretation and display. BLE, Raw Input, HID takeover, user configuration, and the connection flow were not changed.
  The display switch of a real RC003 from sleep to wake still needs a manual retest.

### 2026-09-08 Administrator key permission can be removed normally across multiple portable versions

- Fixed portable 「移除权限」 being wrongly blocked by an old test-ZIP extract directory. The program previously registered
  each portable copy by the EXE’s full path, but only checked whether the old directory still existed, not whether the old version was running, so an old version kept on
  disk was misreported as “正在使用”.
- 「移除权限」 now revokes, according to the existing confirmation-box wording, the administrator
  key component shared by all MoteDeck versions under the current Windows account. Later, when another portable or installed edition needs custom key mappings, it can be re-enabled and UAC confirmed.
  When the installer uninstalls a single version, the original consumer protection is still kept, and shared components depended on by other portable editions are not deleted by mistake.
- Each frozen-edition registration cleans expired use records whose EXE can already be confirmed not to exist. Records whose content is corrupt, whose hash is abnormal, or that cannot be
  read reliably continue to be kept and are not deleted automatically. This round only ran source and affected-scope checks, and did not build,
  package, or publish. Real UAC removal and re-enabling on another version are a checkpoint pending live verification.

### 2026-09-07 Safe key downgrade when the administrator component is unavailable

- Corrected a no-privilege downgrade exception: a physical key that Windows does not recognize, but that was previously learned as a logical key, no longer executes a custom mapping while HID tap
  has not yet taken over.
- While HID tap has not taken over, all Raw Input custom mappings are uniformly disabled. Windows-known keys keep only the original system
  behavior and compensation-release protection. Unknown keys inject no action, and key detection remains available. Mappings resume normally after HID tap is restored.
- The pre-release review covered key handoff, repeat and long-press, exception compensation-release, voice release, single instance, autostart, and the administrator helper.
  `candidate.24` cross-machine logs found no evidence of errors, typematic, or a stuck key.

### 2026-09-08 Manual entry of Win system shortcuts and lock-screen execution

- The key-mapping capture dialog gained a “按键录入 / 手动输入” switch. Manual mode first stops the capture hook, then accepts
  text formats such as `Win+L` and `Lctrl+Win+左/右箭头`, so capture does not first trigger the lock screen, Start menu, or a desktop switch.
- Mapping-specific parsing supports letter case, a full-width plus, and common Chinese key names. A lone `Win` is saved as left Win.
  `Ctrl+Alt+Delete` is explicitly rejected. Voice-shortcut parsing and WeType’s “无需设置 / 禁止录入” rules are unchanged.
- `Win+L` no longer treats a successful key-event submit as a successful lock. It now uses the Windows-specific lock-screen interface. Other Win
  combos still use the existing `SendInput`, failure compensation-release, and retry path.
- This round only ran affected-scope tests, the Windows secure-hotkey probe, Python syntax, QML checks, and a diff check,
  and did not build, package, or publish. Real `Win+L`, virtual-desktop switching, and each RC003 gesture are a checkpoint pending live verification.

### 2026-09-08 Front-loaded validation in the key-edit dialog

- Click, double-click, and long-press actions reuse the same legality checks as the final save, inside the edit dialog. Illegal content is shown directly
  as a plain-language red prompt and 「完成」 is disabled, so the UI model is not written first and then reported as an error at the bottom of the page.
- `saveDraft()` also gained a hard intercept, so programmatic entries such as save-on-exit cannot bypass it. The user can continue editing until the content is legal,
  or discard the draft with 「取消」 or the close button. This round passed pure-logic, live QML off-screen interaction, and minimum-window checks,
  and did not build, package, or publish.

### 2026-09-08 Withdrawal of physical combo mappings on the remote

- Live-device logs from 2026-08-20 through 2026-09-08 recorded 2494 RC003 key edges, and not once were two
  physical keys down at the same time. A TV+Up live test also delivered no overlapping edges. The HID descriptor and automatically constructed reports can only
  prove format capacity, not that the remote firmware actually supports it.
- Combo-mapping content was removed from the keys page. The top device track became a selected “小米遥控器2 Pro” and a gray
  disabled “其他设备支持中...”, and only the 13 single-key mappings remain below.
- Old `combo_bindings` data continues to be kept for downgrade compatibility, but the current version does not enable combo recognition, and no longer lets
  an invisible old configuration delay or swallow a single-key action.

### 2026-09-08 Key capture and WeType running-state fixes

- Fixed a keys-page capture regression introduced by `b3122b9`: key mappings use an independent capture entry and are no longer subject to WeType and
  Windows voice-input voice-shortcut restrictions. The voice page continues to keep WeType “无需设置” and to forbid capture.
- WeType status-bar control clicks only a visible window. On press, WeType is first temporarily activated through the Windows input service; the
  status bar is confirmed visible and then clicked, and the original IME is restored after submit completes. The old WeType shortcut is no longer executed. A click or message post
  still does not count as success; the same-process “语音输入” panel must be confirmed to have actually appeared.
- Running state gained the voice program, the latest result, and the update time. After audio ends, 「正在收尾」 is shown first. If the panel did not open,
  the output endpoint failed, audio was empty, or teardown failed, the settings page is written back. 「上次正常」 is shown only after the target entry has opened, non-zero PCM has been received, and
  panel close and restoration of the original IME have been confirmed.
  Program install/process state, configuration readiness, and the latest run result no longer share one green status.
- This round only ran affected-scope tests, Python syntax, live QML off-screen checks, and a diff check, and did not build,
  package, or publish. A real RC003, WeType recognition, and on-screen text are a checkpoint pending live verification.

### 2026-09-08 HID lease renewal and output-endpoint status sync

- A `gadget_intercept_lease_expired` after the HID administrator component has already validated is not a failure to obtain permission. The old implementation
  renewed the lease and ran key business callbacks on the same thread, so slower operations such as the WeType panel could overrun the two-second lease. Renewal is now kept by an independent
  thread and stops in a bounded way when the connection closes. A blocked business callback no longer lets HID takeover expire on its own.
- After an output-endpoint pre-check is saved successfully, diagnostics are refreshed automatically, and an old in-flight diagnostic result does not overwrite the new configuration. When the recommended
  endpoint is already in use, 「应用」 is no longer shown. The 「选推荐端点」 shortcut is provided only when the recommended endpoint is not in use. A dropdown selection
  still pre-checks and saves automatically.
- 56 HID checks and 326 settings-controller, diagnostic, QML-contract, and live off-screen rendering checks passed. This round did not build,
  package, or publish. Real RC003 long-held keys, WeType voice, and sleep resume remain a checkpoint pending live verification.

### 2026-09-08 Application icon update

- The main program, window, installer, shortcuts, and notification-area status now use the new line-art microphone icon, still in the original
  `#4AA8FF` blue. Waiting, closed, and unavailable states continue to share the slashed icon, and status logic is unchanged.
- A Windows `.ico` containing nine sizes from 16 to 256 pixels was regenerated. This round did not build, package, or publish.

### 2026-09-08 candidate.25 afternoon fixes and portable test package

- This package incorporates the volume-key extended flag, independent HID lease renewal, output-endpoint status sync, the new application icon, and the key-capture and
  WeType voice running-state fixes. Source of the two Cython privilege modules was unchanged, but they were regenerated with the complete build.
- The sole complete entry `build/build-candidate.ps1` passed: the complete unittest, public-boundary, third-party notices,
  resource-release, Cython compiled-state privilege tests, PyInstaller, frozen main program, administrator HID helper, and Qt
  runtime checks all passed.
- The source commit is `3fa1ff0`. The build input was 220 files, source fingerprint SHA-256
  `D65BB0F57E6DA83CD9D33F8D5B449215BF00C9AAEDBD075643140431CFB7464B`. The build-artifact
  fingerprint is `878E221FA8F08B439F4925CCE5B433E46932B6DB03914E8E78433251433414B5`.
- The unsigned local test package is `MoteDeck便携测试包-candidate.25.zip`, size 163,130,858 bytes,
  SHA-256 `BABEF2F29B2A56F3830AA5DF0265FD0416A8E530FD25EBB29CC4FF093594B236`.
  Both the in-package version and the only top-level directory are `0.2.0-candidate.25`, with 2126 files. A real RC003, WeType
  recognition and on-screen text, long HID lease renewal, and endpoint status still await manual live verification.

### 2026-09-08 candidate.24 WeType button control and portable test package 024

- WeType now uses only status-bar voice-button control: the voice window opens when the microphone button is pressed and ends when it is released.
  WeType shortcuts are no longer captured, validated, simulated, or executed. Sogou, custom programs, and Windows voice input keep their original paths.
- The sole complete entry `build/build-candidate.ps1` passed: unittest 2516 passed, 7 skipped by environment.
  Public-boundary, third-party notices, resource-release, PyInstaller, frozen main program, administrator HID helper, and Qt runtime
  checks all passed.
- The source commit is `44a4280`. The build input was 219 files, source fingerprint SHA-256
  `5B1E30F234038CE882EE5E77BA2E77A8BB0A3CEE8DDD76BCAD230FA7B44E5687`. The build-artifact
  fingerprint is `586FF419180E77DD96DB20808F214E49509A8AC168E3646C5E7ED2A2D8F0FFD5`.
- The unsigned local test package is `MoteDeck便携测试包-024.zip`, with in-package version
  `0.2.0-candidate.24`, a single top-level directory, 2124 files, and one root-level main program. A real RC003
  key, WeType recognition and on-screen text, notification-area restore, old-version takeover, and long-running use still await manual live verification.

### 2026-09-07 Direct WeType voice-button control

- Local verification showed that WeType `2.1.3.18` does not respond to this program’s tested Windows simulated-keyboard path, even when MoteDeck
  and WeType both run with administrator privileges. The historically successful path actually used the WeType status-bar voice button.
- On microphone-button press the WeType voice button is clicked directly and the voice window is confirmed to appear; on release it is clicked again to end. If open fails,
  `MIC_OPEN` is not sent. If end fails, the state is kept for a retry on disconnect or exit. A leftover window older than 5 seconds is only
  attempted to be closed inside the same WeType process. A new session invalidates an old teardown task.
- WeType shortcut capture, sync, validation, and send are all disabled, and the UI shows “无需设置”. Old configurations are read only for compatibility.
  Sogou, custom programs, and Windows voice input keep their original paths.
- Direct local control succeeded on open and end for 3 consecutive rounds. Of 133 cases in the affected scope, 132 passed and 1 was skipped by platform
  condition. This round did not build or package. Real RC003 audio, WeType recognition, and on-screen text await live verification.

### 2026-09-07 candidate.23 user-flow and test-package preparation

- Voice-shortcut capture continues to use the Windows low-level keyboard hook as the primary path, with the settings-window Qt keyboard event as fallback. After a successful
  capture on either channel, listener cleanup is finished first, then the shortcut is validated and saved against the currently selected voice program.
- Sogou readiness remediation is bound to this hold session. When the user releases quickly, an old session ends, or a new session has already started, the old task
  no longer starts the Sogou component, so a voice window with no matching teardown does not appear after release.
- The device page and other settings lists uniformly use the global `0.5` thin separator, and General settings no longer forces it to 1 pixel on its own.
- 106 affected-scope checks covering shortcut capture, IME validation, hold/release, Sogou remediation, and shared settings rows passed.
  The complete build entry then passed 2516 tests, and resource-release, PyInstaller, frozen-program, and Qt runtime checks passed.
- The build flow can now recognize a development-edition window child process spawned from a virtual environment and exit normally. Historical local test packages, smoke directories, and
  UI-audit directories are no longer misjudged as source by the public-boundary check.
- The unsigned local test package is `MoteDeck便携测试包-023.zip`, with in-package version
  `0.2.0-candidate.23`, a single top-level directory, and one root-level main program. A real RC003 and IME flow await live verification.

### 2026-09-07 Voice-shortcut validation by program

- Before a voice shortcut is saved, it is validated against the currently selected voice program. Sogou Voice Assistant `1.0.1.3272` keeps its at-most-
  three-key, single-key, and combo rules. WeType `2.1.3.18` keeps its modifier, key-count, disabled-function-key,
  and Windows IME-switch combo restrictions.
- A non-compliant capture is no longer saved. The UI restores the previous shortcut and states the reason directly. A custom program continues to allow an ordinary single key.
  Windows voice input remains fixed at `Win+H`.
- Name conversion was completed for the generic modifiers, Win, direction, punctuation, numeric-keypad digits and operator keys, and function keys used by the Sogou configuration.
  A numeric-keypad Enter that cannot currently be distinguished reliably explicitly requires a different key, and does not pretend to be supported. 25 related-module
  and 3 settings-save call-chain targeted checks passed. Nothing was built or packaged.
- The WeType shortcut validation in this section belongs to the scheme then in use, and has been superseded by “Direct WeType voice-button control” above.
  The validation conclusions for Sogou, custom programs, and Windows voice input remain valid.

### 2026-09-07 Actual-speech entry, centered settings rows, and shortcut capture

- When the Sogou process is already running and the voice window has not yet appeared, the 「实际说话」 test is no longer blocked, and the user is no longer misled into
  exiting the program. When the voice key is pressed, the existing controlled flow still opens the voice window.
- Shared settings rows are now vertically centered as a whole, so the name, input box, note, and status no longer look visually high because of different font sizes.
  The “程序启动 / 系统设置” description row in the voice-program area, which had no operational effect, was removed.
- The 「语音按键」 note is unified as “仅支持录入“按住型”快捷键”. Before capture listening is truly ready, 「正在准备…」 is shown,
  and the user is prompted to press a key only after it is ready. During an explicit capture by the user, keyboard events forwarded by remote-control software can be received;
  ordinary listening still rejects injected events.
- Fixed a problem on some Windows environments where the low-level keyboard hook started successfully but received no keys: the original exact-capture channel was kept,
  and an application-level Qt event-filter fallback was added. After either channel completes, listening is stopped before save, avoiding a duplicate capture or a leftover listener.
- The original 24 targeted checks remain valid, and 19 new affected-scope cases passed. The user has confirmed that the intermediate fallback implementation can be captured manually.
  The final source still awaits manual confirmation after the development edition is reopened.

### 2026-09-07 candidate.21 Sogou voice window and notification-area restore

- Sogou-component warmup at program start, which had no matching key release, was removed. The Sogou program can still start according to settings. The controlled readiness check runs only when the remote
  voice key is actually pressed, and a single shortcut key-up is sent on physical release or audio stop.
- After the window is hidden, an ordinary activation event on the notification-area icon uniformly restores the normal window, so a double-click on the icon is not ignored.
- `candidate.20` local logs already confirmed that after Bluetooth recovered, direction keys were recognized, and that three live voice sessions all received press, valid audio,
  physical release, and audio stop, after which the Sogou window was not visible. On 2026-09-07 the user confirmed live with `candidate.21`:
  after closing a leftover Sogou window and reopening the program, start no longer pops it again; pressing the remote voice key invokes it, and
  releasing retracts it.
- 38 targeted checks covering the start gate, voice press/release, late typematic input, and the notification-area source contract passed.
- After a lightweight freeze, the main program `--dry-run`, Qt runtime, administrator HID helper `--self-check`, and ZIP per-file
  verification passed. The local test package is `MoteDeck便携测试包-021.zip`. The full project tests were not rerun.

### 2026-09-07 candidate.20 Three-page usage flow and input-lifecycle closeout

- A late Windows/F5 typematic key event no longer releases the current direction key or voice shortcut early. Key release, disconnect,
  stop-service, and exit still release uniformly, avoiding a double trigger, a stuck key, and a leftover down state.
- Shortcut capture finishes keyboard-listener cleanup before save, so a new combo is not left unwritten or overwritten by the old value. After key detection completes,
  this detection is also ended explicitly before the next input operation is allowed.
- After an audio-channel test temporarily stops the remote service, the service is restored without starting the voice program, so a Sogou
  window does not stay resident after the test. Before actual speech, the service, remote connection, administrator keys, microphone-button mapping, shortcut, and audio endpoint are checked,
  and if one is missing the operation that should be completed first is stated directly.
- Running state left by an already-stopped old service is cleaned before a new service starts. After a successful service restore, a stale restore button and error prompt are cleared,
  so the UI does not keep showing the previous failure.
- The complete unittest had 2501 passed and 7 skipped by environment, and the resource-release gate passed. PyInstaller freeze, main program
  `--dry-run`, administrator HID helper `--self-check`, Qt runtime, and local ZIP integrity checks passed. The local test package
  is `MoteDeck便携测试包-020.zip`, pending regression of the three-page real usage flow and physical devices.

### 2026-09-07 candidate.19 Administrator runtime permission and first-key prompt

- The administrator HID helper was upgraded to generation 8. Runtime files required for injection are stored separately from the helper program. Only
  `LocalService` is given read and execute permission on the runtime files; the helper program itself does not have its permissions widened. Old permissions are corrected automatically when found.
- After this machine ran `candidate.18`, the scheduled task returned success, logs entered
  `attached_waiting_for_hid_io`, and a DLL load failure no longer appeared, proving that permission, injection, and the Gadget connection had passed
  the original failure point. Real remote keys still need to be verified on a host that has the device.
- The device page no longer misreports “attached, first key not yet received” as “请重新连接”. It now shows “请按遥控器” and
  hides the ineffective reconnect button. After HID data has already been received, a real channel error still keeps the reconnect entry.
- 124 administrator-component and 3 device-page status targeted checks passed. Frozen HID helper self-check, main program
  `--dry-run`, Qt runtime, and ZIP integrity checks passed. The local test package is
  `MoteDeck便携测试包-019.zip`, pending retesting of real remote keys, voice shortcuts, and a later ordinary start.

### 2026-09-06 candidate.17 Administrator key-helper upgrade and status copy

- The administrator key helper was upgraded to generation 7, so `candidate.16` would not again reuse a generation-6
  helper left by an earlier build. After the first UAC confirmation, a fixed scheduled task runs on demand, and the desktop main program remains at ordinary privilege.
- A helper failure no longer uniformly returns a vague `4`. It can now distinguish helper identity, HID system host, debug privilege,
  target process, runtime file, remote memory, remote thread, and the DLL-load stage, so the issue can be located directly from the log.
- 「按键接收」 and 「遥控器服务」 keep one line of feature description, and an abnormal status is changed to a clear action. Status and description
  are shown in full and stay fixed. The General settings divider is visible again.
- When update check encounters a newer version that has not uploaded a complete package, it prompts directly and no longer falls back to recommending an old package. The program only cleans
  current or expired download caches that it created itself. Unfamiliar files, links, and higher-version directories are kept.
- 174 permission- and injection-related tests passed, and 3 targeted checks of device-page copy and status passed. The frozen program’s
  HID helper self-check, main program `--dry-run`, and Qt runtime check passed. The local test package is
  `MoteDeck便携测试包-017.zip`. The ordinary-privilege live path awaits verification with that package.

### 2026-09-06 candidate.16 Manual check for updates and old-service takeover

- A manual 「检查更新」 was added next to 「运行日志」 on the 「设备」 page. The fixed
  `ZSTDJan/windows-remote-mic-app` GitHub Releases is accessed only after the user clicks. Start and background running do not go online automatically.
  A stable release does not mistakenly use the prerelease channel. Version comparison reads the internal version in the release assets, not the repository tag.
- An installed edition downloads the installer from the same release; a portable edition or a source run downloads the portable ZIP. The program first verifies asset size,
  `SHA256SUMS.txt`, and the SHA-256 digest when GitHub provides one, uses a `.part` temporary file, and supports cancel.
  After the download completes it only opens the folder; it does not automatically install, overwrite, or run the downloaded file.
- Network-read timeout, rate limiting, unfinished assets, an exit race, and recovery after a file is moved were completed. A reversible exit failure
  does not leave the update state permanently busy, and 「重新下载」 reappears when an already-downloaded file does not exist.
- Before the desktop window is created, a historical standalone remote service is taken over safely. If an old edition preempts again, exit fails, or state cleanup cannot be
  confirmed, the current version stops opening and does not continue running with two services.
- The front of the GitHub home page now clearly states that the current public edition temporarily starts as administrator, while still keeping the target architecture of an ordinary-privilege main program plus
  an on-demand administrator helper. This batch’s affected scope of 312 automatic checks passed. Nothing was built, packaged, or published.

### 2026-09-06 candidate.15 Administrator keys, old-service takeover, and test package 015

- Continued correcting real Windows scheduled-task differences: Task Scheduler is allowed to omit settings nodes whose values equal the system defaults,
  and running instances are actively refreshed while waiting for the administrator injection task to end, so a component that has already finished is not still misjudged by stale state as
  running or as an invalid install. When the current account cannot elevate itself, a button that would do nothing if clicked is no longer offered, and the user is prompted directly to switch to
  an administrator account. Task actions, paths, permission principals, the helper hash, and the no-trigger boundary are unchanged.
- Before the desktop program starts, a historical standalone remote service is handled first. When the old service can exit normally, running
  state belonging to that old process is cleared before the in-process service of the current process starts. When exit or state cleanup cannot be confirmed, opening the new version is stopped and an actionable prompt is given,
  and the UI is not entered with the old state. Running-state files are isolated by Windows logon session. Cleanup first claims atomically and then checks the
  PID, so concurrent logon sessions or an old/new process handoff cannot delete each other’s state.
- The device page judges status separately for the real device, Raw Input, HID tap, and the voice-key channel. When user action is needed,
  the right-hand button switches directly to 「立即连接」 or 「重新启动」. Status and notes became short sentences and are shown in full and stay fixed,
  and an ellipsis no longer hides a critical prompt. With a new configuration, clicking the window close button still hides to the notification area by default.
- The final complete unittest had 2430 passed and 7 skipped by environment. PyInstaller, frozen main program, HID helper,
  Qt runtime, and ZIP integrity checks passed. The local test package is `MoteDeck便携测试包-015.zip`, for
  local live testing only. Final review found that an old edition can preempt again between the migration check and the moment the current service actually starts, so `015` was
  therefore superseded by `016` and is no longer to be tested. `012` is likewise kept as a historical record.

### 2026-09-06 candidate.12 Administrator key-task compatibility and test package 012

- Continuing from the local failure of `011`, it was confirmed that Windows may normalize scheduled-task permissions into an equivalent but different
  SDDL: SYSTEM and administrator rights may be split or marked as inherited, and the old check misjudged them as invalid and
  rolled back because it required a fixed text form. Validation now merges actually effective permissions, and still allows only SYSTEM, administrators, and the current user. The current user may only
  read and run the task. Extra principals, extra rights, a real trigger, or an extra action are still all rejected.
- After install, the task object returned directly by the registration call is validated first. It is queried again only when that object is temporarily unreadable. Both the administrator helper
  and the ordinary main program do a bounded re-query of at most 5 seconds only for “task temporarily invisible / temporarily unqueryable”. A real XML, permission,
  path, manifest, or rollback error fails immediately and is not hidden by a retry.
- The administrator helper returns distinguishable exit results for the install, copy, permission, task, manifest, and rollback stages. The ordinary main program
  writes a redacted failure stage, and the UI still only gives a short retry and view-logs prompt. Post-write manifest recheck, copy-failure
  classification, and the install-rollback boundary were also completed.
- 745 affected-scope tests passed with no resource-leak warnings. The final public-boundary scan covered 435 files. The complete
  unittest had 2398 passed and 7 skipped by environment. PyInstaller, frozen main program `--dry-run`, HID helper
  `--self-check`, Qt runtime, and ZIP integrity checks all passed. `011` was superseded by `012`. First live
  UAC, autostart after re-logon, custom mappings, Sogou voice, physical direction keys, and old-version takeover remain a checkpoint pending live verification.

### 2026-09-06 candidate.11 Administrator key permission, close behavior, and test package 011

- Fixed administrator key-component enable still failing after the first UAC confirmation in `010`: Windows supplies an empty `Triggers` container
  for an on-demand scheduled task, and the old check misjudged it as an automatic trigger and rolled back. Only a unique, direct,
  attribute-free, and empty container is now accepted. A real trigger, an extra action, automatic maintenance, and restart-on-failure are still all rejected.
- The main program and logon autostart continue to use ordinary privilege. The current account confirms UAC once the first time the fixed administrator key permission is opened.
  After success, an ordinary start, a repeated start, and logon autostart no longer ask again. A newer helper is not overwritten or
  deleted by an old edition. The administrator helper does not write to the user directory, and the main program only writes one redacted result log.
- The first dialog was simplified to “建议打开管理员按键权限”, with 「打开」 highlighted, and a text-style 「不打开」 provided.
  With a new configuration, clicking the window `×` hides to the notification area by default. An existing legal choice is kept. When 「完全退出」 is chosen, all
  long-lived resources are still stopped completely.
- The successful key-detection test now waits for the real asynchronous stop to finish, and confirms the listener stops only once. Boundary tests were added for the administrator helper’s
  at-most-three instantaneous retries on the same host, stop on the fourth round, reset of the count on a new host, and recovery-to-success after failure.
- The final public-boundary scan covered 435 files. The complete unittest had 2376 passed and 7 skipped by environment. The resource-leak
  gate, PyInstaller, frozen main program `--dry-run`, HID helper `--self-check`, and Qt runtime check
  all passed. The unsigned local test package `MoteDeck便携测试包-011.zip` is kept as a historical build record.
  It was superseded by `012` on 2026-09-06, must not continue to be tested, and cannot be used as evidence for the current candidate or a release.

### 2026-09-05 candidate.10 Permission-wording closeout and local test package 010

- First authorization, administrator-start interception, the settings page, the installer, and the portable notes now uniformly state: the administrator key component is responsible for
  all custom key mappings. When the component is unavailable, all custom mappings are disabled, and only original Windows key behavior is kept.
  This round did not change the key-execution, single-instance, exit, and upgrade logic already completed in candidate.9.
- The final public-boundary scan covered 435 files. The complete unittest had 2351 passed and 7 skipped by environment.
  PyInstaller, frozen main program `--dry-run`, HID helper `--self-check`, Qt runtime,
  Inno Setup 6.7.3 compile, and ZIP per-file hash read-back all passed.
- `MoteDeck便携测试包-010.zip` is kept as a historical build record. It has now been superseded by `011`, must not continue to be tested,
  and cannot be used as evidence for the current candidate or a release.

### 2026-09-05 candidate.9 Full-scope closeout and local test package 009

- When the administrator key component is unavailable, all custom key mappings are uniformly disabled, and only original Windows key
  behavior is kept. After the component is restored, it waits for a real release before taking over again, so a half-gesture, a repeat trigger, or an old long-press state
  cannot leak into the next turn.
- Raw Input start, exit callbacks, listener-generation switches, and the restore flow are serialized uniformly. A listener that has already exited or belongs to an old generation
  can no longer be misreported as ready, and cannot modify the current key state.
- The main program and logon autostart continue to stay at ordinary privilege. The current account confirms UAC once the first time the fixed HID helper is enabled,
  and ordinary start and logon autostart no longer authorize repeatedly after that. Single-instance, cross-version takeover, default full exit, and install upgrade
  continue on the normal cleanup path, and multiple long-lived main programs are not allowed to coexist.
- The installer deletes historical shortcuts only after both new-version file verification and old-version backup commit have succeeded. On a verification, commit, or exit
  failure, the old version and original shortcuts are kept. The build source fingerprint now also covers the two README files, the stop script, and the delivery contract.
- The final public-boundary scan covered 435 files. The complete unittest had 2351 passed and 7 skipped by environment. Resource-release
  retest, PyInstaller, frozen main program `--dry-run`, HID helper `--self-check`, Qt runtime,
  Inno Setup compile, and ZIP per-file hash read-back all passed.
- `MoteDeck便携测试包-009.zip` is kept as a historical build record. It has now been superseded by `010`, must not continue to be tested,
  and cannot be used as evidence for the current candidate or a release.

### 2026-09-05 HID helper and portable-edition takeover closeout

- Fixed the frozen HID helper omitting `VERSION`, which caused an English crash dialog the first time direction remapping was enabled. A helper
  import or runtime exception is now a silent failure code, and `--self-check` must actually be run before build and packaging.
- The current version publishes takeover capability immediately after the live QML window and the full-exit signal are ready, and no longer waits for optional element
  navigation to start. A cross-version start leaves 10 seconds for capability publication, and will not misjudge a normal cold start as an old edition.
- When an old window cancels unsaved changes, save fails, or a normal exit fails, the result is returned to the waiting new version and
  the switch is stopped immediately. An earlier version that cannot return a result also keeps only a 45-second bounded wait.
- The local build and packaging lock was widened to the whole computer. The install script, bundled notes, and legal files are included in the same source fingerprint.
  The internal build version was raised to `0.2.0-candidate.8`, and old test package 007 was voided.
- The final public-boundary scan covered 520 files. The complete automatic test had 2156 passed and 7 skipped by platform or security condition.
  PyInstaller, frozen main program, frozen HID helper self-check, and Qt runtime checks all passed.
- The new unsigned local test package is `MoteDeck便携测试包-008.zip`. The package has only one top-level directory, the root level
  has only the main-program EXE, and the HID helper, `VERSION`, and the source fingerprint are all under `_internal`. Real old-version takeover,
  first authorization, autostart, direction keys, and full exit remain a checkpoint pending live verification.

### 2026-09-04 Immediate reconnect while waiting after a disconnect

- After the remote leaves Bluetooth range, when the service is running normally but has not yet reconnected, the original “重新启动” button on the device page is changed to
  “立即重连”; a click skips the current backoff wait of at most 60 seconds and starts the next connection attempt immediately.
- This operation does not stop or restart the service, and does not create a concurrent connection. Repeat clicks are temporarily disabled while connecting, and after a successful connection
  the normal state is restored immediately. An old-edition service, expired state, or a key-channel anomaly still keeps “重新启动”.
- 469 affected tests covering the connection supervisor, bridge lifecycle, application wiring, Qt controller, and live off-screen QML
  passed, and 1 was skipped by platform condition. This round did not build, package, or publish. A real RC003 still awaits retesting.

### 2026-09-04 Mouse actions enter the unified key map

- The unified action list for click, double-click, long-press, and remote combos now includes mouse left, right, middle, X1, and X2
  click, plus wheel up and wheel down. Actions operate only at the current mouse position, and do not add move, drag, or a standalone press.
- A mouse click sends press and release in the same `SendInput` batch. After a partial send or a submit exception, a
  mouse-up is issued immediately as a follow-up. When it still cannot be confirmed, the specific mouse button is retained, and a retry is made before the next action, reconnect, and exit. Until it completes,
  further injection is forbidden.
- Before implementation, a clean-room method was used to read only official Quicker materials and this machine’s signed assemblies. Injection
  state is kept separate, and press/release ownership is kept consistent. Third-party method bodies, UI, and assets were not copied.
- The precise staging candidate ran 553 cases, with 552 passed and 1 skipped by platform condition. This already included the live off-screen
  QML direct-save integration check, and `py_compile` passed.
- This round did not upgrade the configuration schema, and did not build, package, or publish. An old-edition program cannot recognize the new actions; before downgrading,
  mappings must first be changed back to ones the old edition supports. A real RC003, mouse targets, X1/X2, and continuous wheel still await manual live testing.

### 2026-09-04 Mouse-mapping review and input-ownership hardening

- Fixed a problem where, when settings hot-reload ran concurrently with ordinary key timers, an old click, double-click, long-press, typematic, or combo gesture could read
  the new mapping. Active gestures and callbacks that had already been produced but not yet executed now jointly hold the pre-save mapping, and the new configuration is applied only after they end.
- Before the main mapping sends a left, right, middle, X1, or X2 click, it yields to a physical button of the same name. Element navigation checks the
  five physical mouse buttons before moving the pointer. While a drag is in progress, it no longer moves the pointer first and then reports failure.
- Element-navigation clicks were changed to paired batched `SendInput` with a check of the delivered count. When a follow-up release still cannot be confirmed, the specific mouse button is retained,
  and later clicks, wheel, exit from navigation, and process stop all retry first. Mouse operations do not continue until it completes.
- Final key mapping, the settings UI, input wiring, the Win32 ABI, element navigation, and the standalone export ran 1074 cases in total,
  of which 1073 passed and 1 was skipped by platform condition. `py_compile` and the diff check passed.
- This round did not build, package, or publish. A real RC003, physical mouse drag, X1/X2, wheel, and input state after an abnormal exit
  remain a checkpoint pending live testing.

### 2026-09-04 Portable-edition switch prompt simplified, and silent waiting avoided

- The first confirmation keeps only “旧版正在运行、是否退出旧版并打开当前版本”. When the old edition cannot exit automatically, and when the program is
  double-clicked again during the wait, the only prompt is to choose “完全退出” from the notification area. Internal judgments and repeated explanations are no longer stacked.
- Fixed a problem where, after an old-window raise signal was sent successfully, the program mistakenly believed the user had already been given operating guidance. When the old edition does not
  receive the exit request within 5 seconds, whether or not the window signal was sent successfully, the user is prompted immediately to right-click
  “MoteDeck” in the lower-right notification area and choose “完全退出”. After the old edition exits, the current version continues to open automatically.
- A single waiter, a normal exit, a 180-second final timeout, and request-cleanup boundaries are kept. The old edition is not force-terminated.
- The internal build version was raised to `0.2.0-candidate.6`, to avoid confusion with a `.5` test package that may wait silently.

### 2026-09-04 Portable edition switches safely to the current version on double-click

- Fixed a problem where, when a different directory or an older version was already running, double-clicking the new portable edition only raised the old window and exited the new process.
  Each “version plus directory” now holds an independent running identity. A repeated double-click of the same copy still only restores the original window; clicking
  another copy asks explicitly whether to switch.
- After the user confirms, an old edition that supports a complete-exit request handles unsaved prompts and exits normally. An earlier old edition is brought to
  the foreground, and after the user chooses “完全退出” from the notification area, the same double-click continues to open the current version. The whole process does
  not force-kill the old process, and does not discard unsaved mappings.
- Each logon session allows only one version-switch waiter. The exit request carries a unique number for this switch, and only cleans requests
  written by itself. The new edition starts only after the old edition has exited, request cleanup has completed, and the product-level single instance has reacquired the right to run, all successfully.
- A further double-click while the same new edition is already waiting for the old edition to exit only looks up that version and that directory’s own window precisely. If it cannot be found,
  it states clearly that what is currently displayed may still be the old edition. Once an old edition that supports automatic exit receives the request, the new edition waits quietly
  for background resource cleanup, and no longer pops an incorrect manual-exit prompt.
- The final complete unittest had 1954 passed and 7 skipped by platform or security condition. The public-boundary scan of 510 files,
  PyInstaller main-program and HID-helper builds, frozen `--dry-run`, and the Qt runtime check passed.
- This behavior change was raised to `0.2.0-candidate.4`, to avoid confusion with a `.3` build that did not include portable takeover.

### 2026-09-04 An overwrite install can recognize old and new versions and take over safely

- The program, PyInstaller, the installer, and CI now use the same `VERSION`. The current window title shows
  `0.2.0-candidate.4`, so it is not impossible to tell which edition actually started when an old installed edition’s version number is higher than the new install package.
- The install-complete page opens the newly installed version by default, but does not automatically start the remote service. While an old edition is still running,
  the installer first stops the old remote service normally. The old settings window is brought to the foreground and the user is waited on to exit completely. The installer no longer
  force-kills for the convenience of overwriting and risks losing unsaved mappings.
- Even on a first install, when the target directory does not yet exist, programs of the same name running in other directories are still checked. When an old portable edition is found,
  the old window is raised and the install is stopped. After the user fully exits the old edition and retries, the install-complete page can then be sure it is opening the new version.
- After a new install and after an old-configuration upgrade, closing the window exits completely by default. After the user actively chooses “隐藏到通知区域”,
  background running can still be kept. This migration solves the problem where the taskbar “关闭窗口” actually only hid the window and looked as if nothing happened.

### 2026-09-04 The finished-product directory keeps only one user entry

- A newly built root directory keeps only `RemoteMicRC003.exe`. The standalone administrator HID helper still keeps its original privilege
  isolation and narrow responsibility, but is moved to `_internal`. It is invoked automatically only by the installer, “修复权限”, and the fixed scheduled task.
  The user does not need to, and should not, open it manually.
- An overwrite install precisely deletes a helper EXE left at the root of the install directory by an old edition. Local builds and CI both check that the root
  may have only one EXE, so an internal component is not again exposed as a second program entry.
- 172 related targeted tests and the final complete unittest of 1954 cases passed, with 7 skipped by platform or security condition.
  Public-boundary, frozen-run, and Qt runtime checks passed, and the installer was rebuilt. An overwrite install, first authorization, repair
  of permissions, and logon autostart remain a checkpoint pending live testing.

### 2026-09-04 Safely exit the old edition before an install upgrade

- Before an overwrite install or uninstall, processes are no longer force-killed by a fuzzy process name. The current version uses a one-time file to ask the same desktop main
  process to complete a normal exit. When there are unsaved key changes, the window is restored so the user can choose to save, not save, or cancel.
- During exit-request handling, new bridge starts, automatic restore, and manual restart are forbidden. When the current version refuses to exit or times out,
  the old-edition control entry is missing, or process identity cannot be confirmed, the installer stops the overwrite and gives a prompt that can be acted on directly.
- A published old two-process edition first stops the bridge normally and confirms its exit, then raises the settings window that is still running, and waits for
  the user to save or discard unsaved changes and choose “完全退出”. The old tray control window must belong to the target bridge PID,
  so an exit command is not sent by mistake.
- An extra UAC is requested to close an old administrator process only when a permission shortage is explicit. The absence of a control window does not trigger
  a useless elevation. After the upgrade confirms that all old processes have ended, the program-only `_internal` directory is rewritten, but user settings,
  logs, and captured data are kept.
- The final complete unittest had 1920 passed and 7 skipped by platform or security condition, and no
  `ResourceWarning` appeared. This round did not build, package, or publish. A real old-edition overwrite install, an administrator old edition,
  a UAC cancel, unsaved prompts, retention of configuration and logs, and the uninstall flow remain a checkpoint pending live testing.

### 2026-09-03 Single-trigger direction keys, single-process lifecycle, and a pre-authorized HID helper

- Fixed a problem where the same Xiaomi Remote 2 Pro direction key went through both Windows Raw Input and a MoteDeck mapping injection, causing the
  foreground program to move twice. Up, down, left, and right are now executed as a custom mapping only by the earlier-arriving HID tap.
  When HID tap is unavailable, the mapping is no longer filled in from late Raw Input; only original Windows direction behavior is kept.
- When HID tap is lost from an available state, all claimed keys are first released inside the same input-arbitration lock, and only then
  is a fallback made to Raw Input, so the last direction or mapping press does not lack a matching release and typematic-repeat continuously.
- The normal product now keeps only one long-lived `RemoteMicRC003.exe` per Windows logon session. The window, notification
  area, bridge worker, and element navigation are all held by that main process. A repeated start only restores the existing window. Compatibility
  `--bridge` only notifies the existing process to start the service. On upgrade, a controllable old standalone bridge exits normally first and is then migrated.
  An older instance that cannot be controlled safely prompts the user explicitly to exit manually, and does not guess a PID and force-kill.
- The normal element-navigation path is now embedded in the desktop Qt event loop, and no longer creates a long-lived companion process. The hidden standalone entry exists only for
  old-version compatibility. The Right Alt voice physicalizer hook now creates its message queue with a valid `MSG` buffer. The private injection mark
  is defined uniformly by `voice_key_physicalizer_windows.py`.
- The main program and logon autostart continue to use ordinary privilege. After install completes, UAC is confirmed once separately, the standalone HID helper that does not accept
  a PID, program path, or user configuration is copied to Program Files, and an on-demand scheduled task with no logon
  trigger that only runs the fixed `--inject` action is registered. Daily start and logon autostart no longer pop UAC.
- The “设备” page clearly shows an administrator key-component anomaly and provides “修复权限”. When the component is missing, has been replaced, or the task
  definition does not match the fixed contract, custom direction mappings stay disabled. After a successful repair, a running bridge is restarted normally.
- The current pre-authorization method requires the Windows account that is currently logged on to itself belong to the Administrators group. A standard account that enters
  another administrator account’s credentials in UAC cannot obtain an administrator task that the current account can invoke without a prompt. The final complete unittest
  had 1889 passed and 7 skipped by platform or security condition, and logs showed no resource-leak warning. `compileall`,
  source `--dry-run`, a public-boundary scan of 507 files, `pip check`, and `git diff --check` passed.
  This round did not build, package, or publish. Install, autostart after re-logon, physical direction keys, helper recovery, and uninstall remain a checkpoint
  pending live testing.

### 2026-08-31 Open-source release foundation and license gates

- Security reporting, contributing notes, a code of conduct, Issue/PR templates, and Dependabot configuration were added, making the Windows
  RC003 issue scope, privacy boundary, live-device evidence, and contribution license explicit.
- A third-party license directory and an exact inventory for the currently frozen dependencies were completed. Candidate builds now add a dependency-declaration check. Both the installed edition and
  the portable edition carry licenses, corresponding source, and asset-authorization records.
- PyInstaller now explicitly excludes the unused ASIO PortAudio DLL, narrowing the third-party license surface that has no product benefit.
- Windows CI pins the Windows/Python/Actions/Inno Setup entries, and adds manual runs, main/tag
  scope, concurrency, and an overall timeout. Distribution artifacts are uploaded only after a formal tag passes the release gate. A
  GitHub Release is not created automatically.
- Public-redistribution authorization for the current photos and the corresponding source addresses under Qt/PySide6 project control are still unconfirmed. A formal tag will
  be blocked by `check-release-readiness.py --enforce`. This round did not change the internal version number, and did not build,
  package, or publish. After existing feature changes are frozen, a unified switch will be made to `0.2.0-candidate.1`.

### 2026-08-31 Service self-check, voice-result diagnostics, and first-invoke fix

- Bridge running state was upgraded to schema 2, which is compatible with the old file, adding version/build origin, BLE, Raw Input,
  HID tap, recent keys, and voice activity, and keeping freshness with a 5-second heartbeat. The settings page no longer shows
  “已运行” from the mutex alone. When another build or both key channels have clearly failed, a normal restore is attempted only once while voice is idle. Old state
  or a lagged heartbeat only provides a manual “重新启动”.
- Privacy-limited diagnostics were added at voice start and end. They only compare the foreground process, control class name, focus, and text length, and clearly
  distinguish “面板关闭” from “文字已上屏”. Window titles, text, and voice content are not read.
- Sogou warms up once at bridge start through the registered `SogouComMgr.exe` component entry. After a real key press, if the visible
  voice window is still not ready, the fix is checked only once more, and the shortcut is not sent in a loop. WeType reuses the same result diagnostics
  and does not apply the Sogou warmup.
- “显示桌面” was changed from a toggle-style `Win+D` to a one-way `Win+M`, so a repeated report from the remote no longer restores windows.
  Other built-in actions keep their existing behavior. Full exit continues to wait for the bridge to clean up normally, and no new force-kill path was added.
- After automatic checks complete, a real RC003, Sogou/WeType, and a target input box are still needed to verify first invoke, on-screen text,
  repeated “显示桌面” presses, and full exit. This round did not build, package, or publish.

### 2026-08-30 External display name unified as “MoteDeck”

- The window title, notification area, user prompts, installer, Start menu, desktop shortcut, and public usage notes now uniformly
  show “MoteDeck”. An upgrade install deletes exact old-name shortcuts created by an old edition of this project, so two sets of entries do not coexist.
- `RemoteMicRC003.exe`, the installer filename, `%LOCALAPPDATA%\RemoteMic\RC003`, the autostart
  key, the mutex, and internal module names are unchanged. Existing installs and user configuration need no migration.

### 2026-08-30 Unified desktop-program lifecycle and three-state icons

- An independent “通用设置” group was added under “运行日志” on the “设备” page. The three rows do not show a left decorative icon.
  The user can explicitly enable start with Windows, have the program automatically run “启动桥接” once after it opens, and choose whether closing the window
  hides to the notification area or exits completely. The three options are not bound to each other. Hide is the default. Full exit first stops the bridge normally, and
  on failure restores the window and prompts.
- The Qt desktop program uniformly holds the taskbar window and the notification-area icon. A bridge child process started by the settings program no longer shows
  a second icon. Service not started, waiting for the Xiaomi Remote 2 Pro, and Xiaomi Remote 2 Pro connected show
  a gray slashed microphone, a gray microphone, and a blue microphone, respectively. The window and taskbar icons update in sync.
- The configuration schema was raised to 9. Logon autostart writes only the current user’s `Run` entry. Source mode uses the absolute
  `src/launcher.py` entry; the frozen edition uses the current EXE. The installer does not enable autostart for the user. Uninstall deletes only
  startup items owned by this program.
- Fixed a problem where the settings process could still remain after “完全退出” was chosen from the notification area. After exit is confirmed, the window-close
  event is allowed to exit for real, and is no longer stopped again by the “关闭时隐藏到通知区域” rule. When no bridge is running, exit is immediate.
  When the bridge is running, the service is still stopped normally first. On an exception, a retryable state is restored and the error is shown.
- 700 targeted tests covering lifecycle, configuration, entry, Qt, installer, resources, privacy, and the public boundary passed,
  and 2 were skipped by platform condition. `compileall`, a public-boundary scan of 324 files, and the diff check passed. This round
  did not build or package. Real taskbar association, close-to-hide and restore, logon autostart, automatic bridging, and the three-state icons
  remain a checkpoint pending live testing.

### 2026-08-30 Fixed cross-turn key residue after a long voice press

- Fixed a problem where audio had already stopped, but a late Raw Input microphone down was mistaken for the next turn. A late edge
  is now merged back into the original gesture, and an unmatched host-shortcut press with no matching release is not sent extra.
- Legacy F5 continues only to block native F5 leakage and to assist the closeout of an existing gesture. It does not start, send, or
  release the host voice shortcut. A late F5 up also cannot leak into the next turn, an ordinary mapping, or key detection.
- The complete unittest had 1633 passed and 7 skipped by platform condition. Public-boundary, syntax, dependency, and diff
  checks passed. This round did not build or package. Typing and operating the mouse immediately after a real RC003 long press remain a checkpoint
  pending live testing.

### 2026-08-29 Isolation of BLE control from blocking audio playback

- Decoded PCM now enters a 64-frame bounded FIFO quickly. PortAudio blocking writes are executed serially by an independent playback
  worker, and no longer occupy BLE decoding and ordinary control-event callbacks.
- `AUDIO_STOP` waits for the FIFO barrier and only then runs host closeout. A full queue, a write failure, and a barrier timeout
  all stop forwarding and request a reconnect. Cleanup keeps the ownership order of stopping the worker first and closing the sink after.
- The complete unittest had 1651 passed and 7 skipped by platform or security condition. This round did not build or
  package. Real RC003 short speech, long speech, two consecutive sessions, disconnect/reconnect, and sleep resume are a checkpoint pending live testing.

### 2026-08-29 Restored the system-font packaging scheme

- The current development branch again uniformly uses the Windows system Chinese UI font. The three Noto Sans SC
  font families and their load entries were deleted. Neither the frozen directory nor the local test ZIP contains font files any longer.
- After the system font changed the key-edit prompt-box bounds, the shared prompt box increased its avoidance distance by its own border. A live
  QML rendering check confirmed that the input box is no longer covered. The complete build gate had 1599 passed and 7 skipped by platform condition.
  PyInstaller freeze and EXE self-check passed. A real RC003 and the host IME still await manual live testing.

### 2026-08-29 Narrowed WeType shortcut sync and fixed settings-page status

- WeType no longer automatically reads or modifies shortcuts through UI Automation, avoiding opening the settings window, controlling
  the mouse, and depending on a volatile UI structure. Remote Mic only remembers WeType’s “按住说话” shortcut in the program. The user
  can enter WeType settings from “打开设置” on the same row and keep it consistent manually. Sogou still keeps silent read, atomic sync,
  and read-back confirmation. Windows voice input remains fixed at `Win+H`.
- Sogou, WeType, and Windows voice input uniformly provide a settings entry on the “语音按键” row. Sogou was changed to
  open its standalone voice-settings window through its own tray menu, and the mouse is never moved. When Sogou Voice is not installed, the button shows
  “去安装”. If the AI toolbox can be found, it is opened and the bottom status bar prompts a manual install; if it cannot be found, only a prompt is shown.
  WeType invokes `wetype_update.exe -showsetting`. Windows opens system voice settings. A custom program
  does not show this button.
- Combo-shortcut editor initialization no longer writes back to the controller, so the first opening of the settings page does not falsely report “设置已修改”. When the bridge
  changes from never connected to connected, a recheck is queued, updating old pre-start results such as “按键接收”, and an overlapping
  diagnostic thread is not started.

### 2026-08-28 Automatic read and sync of voice-program shortcuts

- The configuration schema was raised to 7. Sogou, WeType, Windows voice input, and a custom program each remember their
  “按住说话” shortcut. The old global value is migrated to the previously selected program. Other programs use their own native or fixed
  defaults.
- When switching to Sogou or WeType, the real shortcut is read first. Sogou reads and atomically modifies its own JSON configuration, and
  refuses a rewrite while running. WeType reads and modifies through semantic UI Automation controls in its own settings window.
  It does not write private MMKV, and does not use OCR, fixed coordinates, or process injection. Windows voice input is fixed at
  `Win+H`. A custom program only saves a local value.
- After a new shortcut is captured, the third party is synced first and read back, and Remote Mic is saved only on success. A sync, save, or rollback failure
  all restore the previous UI value and prompt clearly. The complete unittest had 1568 passed and 7 skipped by platform condition.
  A public-boundary scan of 361 files, `compileall`, `pip check`, and the documentation contract passed. This round did not build or
  package. A real RC003, Sogou/WeType rewrite,
  audio reception, and on-screen text remain a checkpoint pending live testing.

### 2026-08-28 RC003 Right Alt release-ownership fix

- Anti-lock logs confirmed that 22 rounds of RC003 Right Alt anomalies contained 27 DOWN events marked `RMICRC03` and
  0 same-mark UP events. 19 later rounds were released by an external program. This private mark is passed by this program to
  `keybd_event`. The direct source this time was not UU.
- When a physical F5 transform successfully injects DOWN, ownership of the matching UP is now registered immediately. Even if a queued business callback
  becomes stale because of disconnect, a mode switch, or exit, cleanup still issues the corresponding UP once. After cleanup starts, this
  generation’s input entry is closed, so a late DOWN cannot arrive after the final release.
- The fallback handles only injections this program explicitly registered, and does not do a speculative unlock of the system Alt state. 213 related cases
  passed and 1 was skipped. The complete unittest had 1536 passed and 7 skipped. This round did not build or package. A real
  RC003 and the host IME still await manual retesting.

### 2026-08-28 WeType-specific toggle protocol

- The physical interaction is still press-and-hold the microphone button to speak and release to end. Settings and configuration continue to stay HOLD-only, and
  tap-to-toggle continuous voice on the remote is not restored.
- When WeType is selected, a physical press is translated into one unmarked virtual-key short tap. A physical release does not stop
  the tail early. After RC003 audio stops, one more short tap ends it. Sogou, Windows voice input, and a custom program
  continue to use the original press and release protocol.
- Automatic-test coverage already exists for WeType’s two short taps, other programs remaining press-and-hold, delayed tail closeout, and exceptional safe release. The complete
  build gate had 1523 passed and 7 skipped by platform condition. Public-boundary, PyInstaller, and frozen Qt self-check
  passed. A real RC003, WeType invoke, audio reception, and on-screen text remain a checkpoint pending live testing.

### 2026-08-28 WeType control-timing correction

- The previous test package put the WeType shortcut press and release in the same zero-interval `SendInput`. Live feedback
  still could not invoke WeType. The current implementation first tries the status-bar button, then uses separate shortcut press and release
  batches as a fallback.
- WeType now first clicks the `wetype.statusbar.window` status-bar voice button and confirms the “语音输入” panel.
  Only on failure does it use separate virtual-key `SendInput` press/release batches, keeping 80 ms, and after audio stops it
  ends on the status-bar or shortcut path that actually succeeded in this turn. Programs such as Sogou continue to use the original press/release protocol.
- Targeted tests for the WeType status bar, shortcut fallback, 80 ms timing, end after audio stop, and isolation of non-WeType programs
  have passed. A real RC003, WeType invoke, audio reception, on-screen text, and a Sogou regression still await live testing with the test package.

### 2026-08-28 Asynchronous closeout of leftover WeType submit

- Live logs confirmed that WeType and Sogou already follow their own protocols separately, and Sogou is normal. WeType can complete speech recognition.
  A standard editable input box can receive text directly on screen. A remote window is prompted by WeType with “结果已复制，粘贴即可使用”.
- After the WeType end is triggered, the remote input path is no longer blocked. The background waits at most 5 seconds for WeType to finish on its own. Only if the panel
  still remains is `WM_CLOSE` sent. A new session or bridge cleanup invalidates an old closeout, so the next turn’s panel is not closed by mistake.
- This program does not read the clipboard, does not paste automatically, and does not change the Sogou protocol. Automatic checks passed. Whether a leftover panel
  disappears as expected still needs a live retest of the current source.

### 2026-08-28 Independent voice-page save and microphone-permission narrowing

- “应用” was moved to the right of “安装虚拟音频”. It is only responsible for re-detecting VB-CABLE, and automatically selecting, pre-checking, and
  saving an available `CABLE Input`. The output-endpoint dropdown was changed to save immediately after a selection.
- Voice program, program path, administrator start, and the voice key were changed to independent automatic saves. They no longer call the key page’s
  overall save, and do not bring in key mappings that have not yet been saved.
- The current voice-page “声音输入” entry and guidance related to setting the default microphone were removed. Only “麦克风隐私”
  remains, which opens the Windows permission page. The program does not change the Windows default microphone.
- Microphone permission no longer shows a fixed “待确认” that the system cannot reliably confirm. Voice program and voice key
  clearly show save status, and a live QML event verifies that a captured voice key has already been written to configuration.
- Bottom success, error, and unsaved prompts are shown by the device, keys, and voice pages they belong to. Switching pages no longer brings
  the previous page’s prompt onto the current page. Unsaved key mappings are shown only on the keys page.
- This addition’s automatic-save, failure-rollback, live QML, and four compact-layout targeted checks passed. Nothing was built
  or packaged. The user still needs to confirm the actual display and operation in the development edition.
- 190 Qt settings-module cases and 1 voice-program QML special case all passed. Basic and FluentWinUI3
  compact-viewport rendering had no overflow or overlap. This round did not build or package. Status is a checkpoint pending live testing.

### 2026-08-27 Key-card and voice-page column alignment

- Key-mapping card height was adjusted from `55px` to `49px`. The page now uses the card’s sole height source directly.
  Under the default and minimum windows, the top view switch, the 13 cards, and the bottom action bar stay separated.
- Voice-page status was uniformly placed to the left of the rightmost button. The status column is fixed at `54px`, and the rightmost-button column is fixed at
  `120px`. The dropdown, path, and shortcut inputs start from the left edit area and occupy the remaining width.
- 185 Qt settings-module cases passed. Basic and FluentWinUI3 live
  QML checks at `640x480` and `720x500` had no overflow or overlap. This round did not build or package. Status is a checkpoint pending live testing.

### 2026-08-27 Quicker URI and remote combo mappings

- Ordinary action input for single-key, double-click, long-press, and remote combos supports
  `quicker:runaction:动作ID或名称?参数`, and only calls the Windows URI handler. Arbitrary
  URIs or shell commands are not opened.
- The keys page added a full-width top switch “单键与手势 / 遥控器组合”. The original detect, restore, and save action bar
  was fixed at the bottom. A combo only allows TV, Menu, or Home as the primary key. The second key is limited to direction, OK, Back, and
  volume up/down. A primary-key double-click/long-press, the microphone, power, and a Home+Menu paired combo are all excluded.
- After a combo hits, the single-key actions of both keys are suppressed. When it does not hit, the primary-key click is kept. Holding the primary key once can
  trigger multiple second keys in sequence. The configuration schema was raised to 6. Old configurations are compatible. A conflicting or damaged combo fails closed.
- 452 affected-scope cases ran, with 451 passed and 1 skipped by platform condition. Actual rendering checks for both Qt styles and the minimum window
  passed. This round did not build or package. A real RC003 and Quicker permission combos await live testing.

### 2026-08-27 DJI entry narrowed and WeType auto-detected

- “当前设备” keeps only RC003. Automatic diagnostics no longer run the DJI Mic 2 recording-endpoint check. DJI’s
  device profile, endpoint-recognition functions, and old-configuration compatibility branches continue to be kept. An old configuration is only shown as RC003 when settings are opened,
  and is not automatically rewritten on disk.
- “语音程序” now includes WeType. The program automatically recognizes it from running processes, uninstall registry information, the Start menu, and standard
  install directories. After a normal install on a new computer, the user does not need to look for a path. WeType is managed by Windows,
  is not force-started with the bridge, and does not show an administrator-start option.
- 309 affected targeted tests ran, with 307 passed and 2 skipped by platform condition. All 167
  Qt settings-module cases passed. A live QML probe confirmed that DJI cannot be selected and that the RC003 page displays normally. A local
  read-only check already recognized the WeType install directory and running process. This round did not build or package. Status is a checkpoint
  pending live testing.

### 2026-08-27 Settings UI changed to device, keys, and voice pages

- The settings window was changed to three pages, “设备 / 按键 / 语音”. The device page concentrates RC003, key reception, the remote
  service, and running logs. The keys page keeps the 13-key physical mapping. The voice page concentrates virtual audio, the output endpoint,
  the target application, the voice program, the voice key, and tests. Original permission and diagnostic results were merged into the corresponding business rows by responsibility.
- “启动” on the device page no longer saves other unapplied changes. Restoring key defaults continues to require a second confirmation. Voice programs now include
  Windows voice input (`Win+H`), and a “试说一句” text input box was added. An audio-channel test can, after the user
  confirms, temporarily exit a running service normally. The service is restored automatically when the test ends, and a restore failure is prompted clearly.
- Old connection, permission, and diagnostic QML pages were deleted. A single-row settings row shared by the three pages was added. Related status copy uniformly
  uses “遥控器服务”. Errors point to the log entry on the device page.
- 418 affected-scope cases ran, with 416 passed and 2 skipped by platform condition, and no failures. Live QML at
  `720x464` and `640x440` had no warnings, horizontal overflow, or block overlap. This round did not build or package. Status is a
  checkpoint pending live testing.

### 2026-08-27 Frozen settings-window startup fix

- Fixed a problem where PyInstaller mistakenly collected another toolchain’s `icuuc.dll` from the build-environment `PATH`. The frozen
  directory no longer shadows Windows system ICU with the wrong DLL, and `PySide6.QtCore` can load normally.
- Frozen `--qt-runtime-check` was added. It truly imports the five Qt modules used by the settings window and confirms that
  `main.qml` exists. Both the local build script and Windows CI list it as a required gate, so the original
  `--dry-run` no longer misses the issue because of Qt’s delayed import.
- The old EXE SHA-256
  `2CE0AF478FCF1447312D65A4B00AEBC189743CD9DDB0DBC34F3F9D094BF1491F` was confirmed
  unable to start the settings window and was voided. The replacement EXE SHA-256 is
  `D6B037743321409AD878B3693EC76AD9347CEF70EE601CDC172EFC29363644C1`. Of 1357 complete-build
  tests, 1350 passed and 7 were skipped. The frozen Qt check and actual window startup both passed.

### 2026-08-27 Settings-UI interaction and display fixes

- Fixed a skewed selected background on the left and lag when clicking to switch pages. Navigation buttons no longer maintain a second selected state. On press,
  the page switches immediately, and the background bounds match the button bounds exactly.
- Windows prefers the system Chinese UI font, fixing occasional Chinese glyph mismatches on complex pages and popups.
  When the system font is unavailable, it still falls back to the project’s bundled Noto Sans SC. Icons continue to be rendered with a separate icon font.
- The height of the 13 key cards was increased from 42 to 55, borders were thinned, and non-title text was enlarged and darkened. The keys page’s
  repeated service prompt at the bottom was removed. The default window was adjusted to `720x500`, and the minimum window to `640x480`.
- “实际说话” was changed to a multi-line input area at least 150 high, and the standard bottom bar that squeezed it was removed. The key-edit, shortcut-
  capture, and actual-speech popups share the same Fluent close button.
- All 182 Qt settings-UI module cases passed. Windows Fluent live window screenshots covered the three pages at `720x500` and
  `640x480`, the actual-speech popup, and the key-edit popup. This round did not build or package.

### 2026-08-26 Settings UI and voice-program integration

- The connection page was changed to a compact two-column structure, putting “语音程序” and “语音按键” back into the connection flow. The default is
  “不管理”. After a specific program is selected, a start is attempted with the bridge. When the bridge is already running, clicking “保存并启动
  桥接” applies the new selection directly, and the user is not required to exit the bridge first. A missing program, a UAC cancel, or a start exception
  all leave Remote Mic and the existing bridge unaffected.
- The keys page was changed to a physical diagram, thirteen mapping cards, and mutually avoiding Bézier connectors. Cards show two lines of content with
  “备注优先”. The edit popup saves key capture and an optional note separately. Under a voice action, double-click and long-press remain
  visible but unavailable. Notes are written independently to schema 5 `display_notes`, and do not take part in action parsing or execution.
- Saving a mapping continues to update the model in place. Cards, hotspots, connectors, and the selected state are not rearranged because of a save. After bridge start
  enters the waiting-for-device stage, the UI continuously shows the stage, a rotating status, and the time already waited. The current dropdown item uses
  a light background and bold text.
- Pages reached in this round uniformly reuse compact buttons, input boxes, dropdown arrows, text hierarchy, and the Noto Sans SC font.
  `FluentWinUI3` completed screenshot review of the four pages and the edit popup at `720x464` and `640x440`, with no default
  scrolling, clipping, or misconnected lines. Configuration, the save helper layer, voice programs, and Qt settings passed 275 cases in total.
  `compileall`, a public-boundary scan of 273 files, and `git diff --check` passed.
- This round did not build or package. Status is a checkpoint pending live testing. A real RC003, IME, UU remote, audio
  endpoint, and recognized text are still accepted per `TESTING.md`. This section supersedes the entry
  position and manual-start interaction in the 2026-08-25 entry below. The old entry is kept only as history.

### 2026-08-26 VB-CABLE local channel test and audio timing

- The “检查与修复” page added a user-triggered “VB-CABLE 通道” test. It uses only the currently saved
  `CABLE Input` and the unique `CABLE Output` under the same host API, sends a short synthesized sweep, and uses
  normalized correlation to confirm that the signal actually passed through the virtual audio channel. It is not added to automatic refresh, does not save PCM, and does not
  change the Windows default device.
- The test is mutually exclusive with automatic checks, settings save, and bridge start. It refuses to start when the bridge is already running or the state is unknown.
  The whole test holds the same Windows mutex as the bridge. Endpoint formats are tried one by one with a real duplex open.
  Endpoint enumeration, PortAudio stream open/run/close, and result analysis are all placed in a one-shot child process. On timeout or when
  the settings window exits, the child is terminated and its end is confirmed, so a native audio call cannot stall the main program’s exit.
- Formal playback logs now add output-stream open time, recent/maximum blocking-write time, and underrun count, making it easier to distinguish
  “the remote has PCM” from “a write to the Windows output endpoint blocked”. The affected scope had 445 cases, of which
  442 passed and 3 were skipped by platform condition. The complete unittest had 1304 cases, of which 1297 passed and
  7 were skipped.
  Real VB-CABLE thresholds and end-to-end on-screen text are still live-tested per `TEST-VOICE-008`. This round did not build or package.

### 2026-08-25 Voice-program management

- The “按键” page shortened “按住说话快捷键” to “语音快捷键”, and added a “语音程序” entry.
- An optional management layer, off by default, was added. It automatically discovers the Sogou voice component, and also supports the user selecting another
  `.exe`/`.lnk`. It can be started manually or with the bridge. A failure does not block the bridge.
- Administrator start requests Windows UAC only after the user explicitly checks the option. Remote Mic itself does not elevate, and does not
  copy, install, or package a third-party IME. Sogou, other IMEs, and a real remote environment still await manual live testing.

### 2026-08-25 Settings-window single instance

- The settings window now has single-instance protection independent of the bridge. When the program, taskbar, or notification-area entry is clicked again,
  the new process exits and restores and brings forward the existing settings window. Multiple windows are no longer stacked open. Closing the settings window still
  does not stop the background bridge.

### 2026-08-24 Self-check additions

- **Isolating a late legacy F5**: Direct HID has proven that if an old F5 still arrives late after the microphone button is released, that source
  is isolated until a successful reconnect, and a late down/up is no longer treated as the next voice turn. F5 transform, settings apply, and
  `AudioStopped` closeout are now serialized by the same state lock. Physical HID and an F5 that has been
  “decided but not yet emitted” also atomically choose a unique sender, avoiding two downs and one up. The complete unittest had 1205
  passed and 7 skipped. Application wiring had 113 passed and 1 skipped, with no resource-leak records.
- **The reason Codex does not receive on-screen text has been confirmed**: The current Codex/ChatGPT runs at administrator level, while Sogou Voice is at
  ordinary privilege and `UIAccess=0`. After Sogou detects that the foreground window has higher privilege, it refuses text input. A newly created document
  is also at ordinary privilege, so the same audio chain works. This item only updates the record, and did not modify Remote Mic, Sogou,
  Codex, or user configuration. Ordinary-privilege Codex still awaits manual retesting.

### Builds

- The current `selfcheck1` was built from Git HEAD `43612e3b` plus this task’s worktree. The script’s public-boundary
  scan of 302 files, the complete unittest of 1205 passed and 7 skipped, and PyInstaller and frozen
  `--dry-run` passed. `--help=0` was reviewed separately, with zero differences across 11 source/frozen QML files.
- The local directory is
  `RemoteMicRC003-0.1.0-candidate-20260824-selfcheck1`, with 2072 files and
  320,960,337 bytes. 2067 of those runtime files match `dist\RemoteMicRC003` file by file,
  plus 5 portable-edition license and notes files. The EXE is 5,053,936 bytes, SHA-256
  `5AA9894E20FA05183BC2E5CEDDD342B148F36867262D899A9DD90CEEBCD174BF`.
- The portable ZIP is
  `RemoteMicRC003-0.1.0-candidate-20260824-selfcheck1-portable.zip`,
  size 127,308,081 bytes, SHA-256
  `B110C4D44AAD62060B597AF02D875D5D06576EA039F4187895AF4B2BC7AE94C4`. After a complete extract
  there is only one version top-level directory, and 2072 files match the local directory file-by-file SHA-256.
- The hash manifest is
  `RemoteMicRC003-0.1.0-candidate-20260824-selfcheck1-SHA256SUMS.txt`.
  This package’s real RC003, UU, Sogou on-screen text, and ordinary-privilege Codex remain a checkpoint pending live testing.
- A formal build gate was run from clean source at the fix commit `0b6d5aaa4d85fbab0add1252034cf0f3fd2967f0`.
  A public-boundary scan of 278 files, the complete unittest of 1165 passed and 7 skipped, and
  PyInstaller and frozen `--dry-run` passed.
- The current local candidate directory is
  `RemoteMicRC003-0.1.0-candidate-20260823-hold4`, with 2062 files and
  320,902,537 bytes, and zero missing, added, or content differences versus `dist\RemoteMicRC003`.
  The EXE SHA-256 is
  `64A329A51BE6C181FF4928463CD9DC6078A8B6C8B6A853EFD0379E75226CFCC4`.
- `--help=0`, `--dry-run=0`, and an invalid HID-injection PID `=4`. 6 product QML files match the source.
  The frozen settings window in an isolated configuration directory stayed alive off-screen for 5 seconds, confirming that frozen QML can actually load.
  The fixed resource hashes for Frida Gadget and VB-CABLE are
  `B566D70189B6D551AD8F4E0BEA24DE08A3D4C0F559BB35B2BDB67D45182240C2` and
  `B950E39F01AF1D04EA623C8F6D8EB9B6EA5C477C637295FABF20631C85116BFB`.
- `hold4` did not produce an outgoing ZIP. Currently only automatic verification and a local build have been completed, which does not mean a real RC003 has
  passed first-key, bridge-exit warning, or press-to-talk acceptance.
- Earlier, `hold3` ran a formal build gate from clean source at the fix commit `83adfba`. A public-boundary scan of
  290 files, the complete unittest of 1157 passed and 7 skipped, and PyInstaller and frozen self-check
  passed.
- The earlier local candidate directory was
  `RemoteMicRC003-0.1.0-candidate-20260823-hold3`, with 2062 files and
  320,901,336 bytes, matching `dist\RemoteMicRC003` file-by-file SHA-256. The EXE SHA-256
  is `8FF6A4840653035AA001746E0957159C33297BBBEA233AD9F6ED043112B38B0E`.
- `--help=0`, `--dry-run=0`, and an invalid HID-injection PID `=4`. 6 QML files match the source.
  The new bridge warning has entered frozen resources. Old release-follow-up text and On-request special files are all zero.
- The portable ZIP is
  `RemoteMicRC003-0.1.0-candidate-20260823-hold3-portable.zip`, size
  127,256,558 bytes, SHA-256
  `33C53BB6AC59AFE8EC661D051AE60EA16290F882971E49F3D46BE6BAB697B1B2`. After a complete extract
  there is only one `hold3` top-level directory, and 2062 files match the local candidate file by file.
- The above record for `hold3` only represents the automatic verification and build at that time, and does not mean live acceptance had passed.

### UI

- **Withdrew a three-key default that had not been established on a live device**: `Alt + Space` opens the window system menu through UU,
  but further live testing also proved that the hold edge of `Ctrl + Alt + F8` is extremely unstable after UU, so it was not
  shipped as a new-configuration default. New installs, restore-defaults, and UI prompts continue to use Right Alt. An old user’s
  already-saved custom combo is not overwritten. Sogou always uses the press-and-hold type. Historical `triggerType:free`
  comes from another toggle entry, and cannot be used to claim that the user switched modes. TOGGLE is recorded only as a pending compatibility
  proposal, and the product entry is not restored this time.
- **Connection-page dropdown options are easier to recognize**: “设备” and “语音输出” share the same single-select dropdown control.
  After it expands, the currently selected item is bold. The only CABLE Input that can be determined as WASAPI (or DirectSound when there is no WASAPI)
  is marked “（推荐）” in the UI. The mark is not written into the endpoint name, is not selected automatically, and does not change save,
  bridge start, or audio routing.
- **Edited actions display immediately**: After a preset action is selected in the three editable dropdowns for click, double-click, and long-press,
  the input box, popup state, and mapping model are synced immediately, and no longer wait to refresh only after “完成” is clicked.
- **Unified unsaved prompt**: After a real change to a mapping, the press-to-talk shortcut, the output device, device selection, or
  restore-defaults, the bottom shows a red “设置已修改，尚未保存。” A save failure
  continues to keep it. It is cleared only after a successful save. A specific error is always shown first.
- **Warning when the bridge is not running**: When the settings window opens, it verifies whether the background bridge is running. The connection page and the keys page
  show a red warning when it is not running or cannot be confirmed, making clear that the microphone button will not trigger voice through this program at that time.
  After a successful start, it notes that the first connection and the supplementary key channel becoming ready may take about one minute.
- **The warning recovers automatically after the bridge exits**: The main window now verifies background-bridge liveness every two seconds, and checks immediately when
  the window is reactivated. After the bridge is exited from the notification area, the settings window does not need to be reopened or clicked for detection.
  The red warnings on both pages recover automatically. The most recent start-failure reason and PID result are not overwritten by polling.
- **The first key on the supplementary channel can already confirm and capture**: The detection prompt no longer requires waiting for “已就绪” before pressing a key.
  After the channel shows “已连接”, press once directly. Local detection likewise times out and releases after 60 seconds. When only the supplementary
  channel is available, the complete known-key table is used, and only Back and the volume keys are no longer accepted.

- **Key-matrix header aligned with data columns**: The header and data rows originally used two independent
  `GridLayout`s, and the first data-row column was also stretched by an inner layout, causing the “单击 / 双击 / 长按”
  titles to be visibly misaligned with the actual content. The key column and the edit column are now fixed, and the middle click, double-click, and long-press
  three columns strictly split the remaining space equally. The header and data rows continue to share the same rules. Both themes and the
  `1024x720`, `683x480`, and `640x480` window sizes all passed live QML coordinate, equal-width,
  non-overlap, and scrollbar-margin regressions.
- **Key mapping changed to a full-width matrix**: The old remote photo and two-column card view were removed. The 13 physical keys
  are uniformly shown in four columns: “遥控器按键 / 单击 / 双击 / 长按”. Column titles were strengthened, and inter-row
  separators do not run through. Live key detection continues to locate and highlight the same row. Each row’s “编辑” popup reuses the original
  mapping model, shortcut capture, and save entry. The primary voice mapping remains paused, but double-click/long-press settings are kept.
- **Unified settings frame**: The window was changed to a fixed-height top product/page navigation, an independently scrolling content area, and
  a single bottom feedback bar. Ordinary results such as save and open-system-settings use neutral feedback. A real error is shown first.
  The keys page no longer repeatedly renders the same group of status text. Closing the settings window still does not end the background bridge.
- **Connection page rearranged to the actual workflow**: The order is unified as device, RC003 voice output, background-bridge
  start result, and the save/start command. “仅保存设置” and “保存并启动桥接” continue to call the original two
  independent entries, and the semantics are not merged. The start result is clearly not the RC003 live connection state. The restore entry was changed to the
  accurate “恢复按键与语音默认”.
- **Permissions page rearranged by responsibility boundary**: It is divided into required-to-run, optional enhancements, manual operations, and troubleshooting.
  Only RC003 shows Bluetooth, HID tap, VB-CABLE, and host-voice-shortcut notes. DJI Mic 2
  shows its own Windows recording-input notes. The page does not fabricate an “已授权” state, does not copy the driver-install
  flow, and does not describe administrator privilege as a requirement of the whole program.
- **Responsive layout and keyboard operation**: Page content is limited to a maximum width, and horizontal scrolling is forbidden. In a narrow window, when
  Tab moves to a control outside the viewport, it scrolls automatically. The last item can still return to the top navigation, and no in-page focus
  trap is formed. The existing key matrix, BLE, and audio path were not in the scope of this UI rearrangement.

### Fixes

- **A default must not hide an old nested shortcut**: Configuration loading now first normalizes voice
  fields that actually exist on disk, then merges defaults, so an old file that has only `voice_hotkeys.hold` and no top-level `voice_hotkey`
  is not changed by mistake. The historical migration target for an old toggle style, Ctrl+Win, and a wrong `lalt` continues to be Right Alt.
  Tests of a generic three-key send order, reverse release, and failure follow-up release are still kept, but it is no longer the default.
  The unstable UU hold-edge issue is in `TEST-VOICE-007`, and is not currently claimed as solved.
- **An old voice configuration made the microphone button only type a date**: It was verified that the machine under test still saved a schema 1 toggle-style configuration,
  the old microphone action had not been successfully reselected and saved, and the background bridge had also not started. The original microphone button therefore entered the foreground.
  This evidence is not a failure after the new press-to-talk path had started. Later logs at 15:26 on 2026-08-23 proved
  that the new-edition bridge later received valid voice data and reloaded settings. The program continues to refuse automatic conversion of an old
  toggle-style configuration. The error was changed to show “话筒键”, and requires the user to choose explicitly and save to start.
- **A no-benefit release follow-up created product ambiguity**: Later valid logs repeatedly proved that a follow-up shortcut had already been queued
  and sent, but did not bring a reliable host effect. The UI switch, configuration field, timer, and delayed
  tap have now been deleted. An old field of `true` also does not trigger an extra action.
- **Unclear prompt when live key detection temporarily has fewer keys**: When the supplementary key connection is closed, the UI states clearly that keys
  Windows recognizes directly can still be detected, but keys such as Back and volume may temporarily be undetectable. After the supplementary channel
  recovers to “已连接”, press a special key once directly, and no longer loop-wait for “已就绪”. Detection status does not directly
  show an internal channel code.
- **The first key on a cold start has no response, or only succeeds on the second try**: Logs confirmed the bridge was not running at 17:58.
  After start at 18:00:37, the supplementary key channel first became ready only at 18:01:23. The detection UI now distinguishes
  Windows channel started, supplementary channel connecting, and both channels ready. The one-shot background detection wait was
  extended from 15 seconds to 60 seconds. Live logs after 18:01 already confirmed fast key capture and that both voice turns were valid
  signals. The new UI prompt still awaits a `hold3` live retest.

- **Original direction keys leaked to the foreground while a remote direction key was held**: The old interceptor swallowed only one physical press and one release
  record each. Direction-key repeats generated by Windows about every 60 to 80 milliseconds during a long press bypassed
  the mapping, causing the cursor to move first and then type the configured combo. Pressed state is now saved from the device-side report.
  All repeats of the same physical key are swallowed while held. After the device reports release, already-queued repeats continue to be cleared, and
  the state is lifted immediately after the corresponding Windows release is received. Software-injected mapping keys, other keys, and ordinary keyboard input
  do not enter this state.
- **The special-detection connection froze with no way to exit**: After the old candidate’s eight-second deadline took effect, the formal Bluetooth connection could still
  wait indefinitely, continuing to occupy the background slot and key interception, so the main program had no notification-area icon and live
  key detection could not start. Connection preparation now lasts at most 32 seconds, and after entering key observation there is a further 25-second
  closeout deadline. On timeout, interception is stopped automatically, the background is released, a clear result is written, and the program ends.
- **A short-voice stop overran already-received audio**: Separate CONTROL/AUDIO queues originally let
  `AUDIO_STOP` close the decoder first, and all queued short-stream tail packets were then judged late data.
  The two queues now share a notification sequence number. Sequence allocation and enqueue are protected atomically by the producer lock. STOP
  only drains same-generation earlier audio, and does not swallow the first frame of the next session. Deterministic, cross-session, and concurrent-producer
  regressions passed. A real RC003 short stream still awaits candidate retesting.

- **Voice triggered but there was no sound**: Endpoints of `Windows WDM-KS`, which the current PortAudio blocking playback does not support, are filtered out.
  A same-name view prefers `Windows WASAPI`, and uses `Windows DirectSound` when that is missing. Both settings save and the diagnostics-page automatic selection first truly open, start,
  and close the output stream, and can no longer write an endpoint that can only be enumerated and cannot play into the configuration. When an existing WDM-KS
  configuration is present and a standard CABLE Input is detected, the settings page preselects its WASAPI view, and persists only after the user
  saves.
- **Some keys could not be recognized on the settings page**: Live key detection on the settings page receives both Raw Input
  and Frida HID tap. The tap only fills in Back and volume
  usages lost by the ordinary Windows keyboard path. After either source captures the first press event, detection stops uniformly and does not execute a mapping action.
- **HID tap false-ready and missing logs**: Injection was changed to a hidden standalone child process, keeping PID,
  WUDFHost, and Gadget hash checks. Waiting-for-host, injection, waiting-for-connection, waiting-for-IO,
  ready, unhealthy, and failed states were added. Background-thread creation records only starting, and records ready only after valid HID IO is received.
  Status enters `app.log`, not stdout that is invisible to the window EXE.
- **A repeated-start prompt contradicted the status**: When the settings page starts the bridge, a hidden origin mark is attached. When a
  bridge instance already exists, the child no longer pops a system modal that blocks polling, and instead immediately returns the existing
  definite exit code, so the settings page can accurately show “已经在运行”. A manual `--bridge` start still keeps
  a visible single-instance protection prompt.
- **The background bridge lacked an exit entry**: The bridge process now has a Windows notification-area icon. A double-click can
  open settings, and a right-click can choose “打开设置” or “退出桥接”. A tray exit is posted to the asyncio
  main thread and runs the existing BLE, HID, voice-hotkey, audio, and mutex cleanup, and does not depend on
  Task Manager to force-kill. Closing the settings window still only closes settings, and does not interrupt the bridge by accident.
- **After a short press in toggle mode there was no continuous voice**: Toggle state is now changed only by two independent presses.
  An `AudioStopped` produced by the first release no longer closes the host, and instead continues with `MIC_OPEN`.
  The second press sends the host-close shortcut and a thread-safe `MIC_CLOSE`. A raced audio event does not
  reopen the mic. Press-to-talk mode keeps its original behavior.
  A later product review withdrew the judgment that “持续语音已修复”: the above is only Windows state-machine behavior.
  An RC003 actively continued session may still have zero PCM. TOGGLE is now an experimental path of `BUG-017`.
- **Live key detection failed after settings were opened from the tray**: When the settings page detects that the background bridge already holds HID
  resources, it requests the next key capture from the background through a one-shot local-file IPC. The background returns the logical key and
  swallows that down/up, and does not execute a mapping. When the background is not running, local Raw Input and
  HID tap are still used.
- **The paired list had one device, but the bridge reported two candidates**: Privacy-safe logs first confirmed that the Windows
  pairing database retained two different RC003 records. After the hidden PnP node was deleted precisely, a system scan
  still rebuilt it. The bridge now runs an UNCACHED ATVV voice-service probe on each candidate only when there are multiple candidates, and
  connects only when exactly one is available. Zero or more than one available still fail closed, and no guess is made by name or order.
- **An old Bluetooth candidate let special detection occupy the background for a long time**: When Windows Bluetooth calls face an old pairing record they
  may not honor cancel, making the original eight-second timeout ineffective. Live candidate checks now run in an independent daemon thread.
  The main loop follows the real eight-second deadline and continues checking other candidates. The same failed candidate does not repeatedly create
  threads. The occupancy prompt also distinguishes a background bridge from the previous special detection.

- **Toggle mode still behaved like press-to-talk**: The same physical microphone press separately produces
  `AudioStarted`, legacy F5, HID, and ATVV mic events. The old local latch treated a later
  source as a second click and immediately `MIC_CLOSE`d. The first source now claims the whole-turn gesture, and other
  sources only merge and no longer toggle. Close is executed only on the next press after physical/audio release. HOLD mode’s
  one key-down/key-up behavior is unchanged.
- **Toggle mode was intermittent, and occasionally typed a date and time**: `AudioStopped` can arrive earlier than a queued
  F5/HID physical release, so the latch cannot be released only by audio stop. The low-level F5 hook also cannot synchronously
  wait for PortAudio initialization. A gesture now must cross both audio stop and all physical ups. F5
  apply handling is posted to the event loop. Repeated audio start/stop is handled only once. The playback endpoint is no longer
  reopened when closing a toggle.
- **Runtime behavior did not change after the voice mode was set**: The settings window saves
  `voice_trigger_mode` and `voice_hotkey`, but the bridge only hot-loaded key mappings, so after the UI
  selected HOLD the logs still executed TOGGLE. The bridge now monitors both settings files at once. When idle, the
  voice mode and shortcut are applied immediately before the next input event. An active session switches after complete closeout.
  Start and hot-apply logs state the actually effective mode and shortcut.
- **After the microphone key was detected, the background kept opening the mic empty**: An `AudioStarted` or ATVV mic event may
  arrive before the F5/HID detection callback. Old logic would first change voice state, then swallow the later physical edge as
  a detection result. A detection gesture is now claimed uniformly by the first source. Later audio, ATVV, F5, and
  HID events are all used only for closeout, and do not send a host shortcut, a playback endpoint, or a device mic on/off command.
  A release grace period and a hard timeout ensure out-of-order events are absorbed and the next normal key remains usable.
- **In toggle mode the first short press was silent, and a long press had to be done first**: Live logs confirmed that
  when `AudioStopped` arrived the physical F5 was still down. Old logic immediately continued with `MIC_OPEN`.
  The device replied `AudioStarted` but no longer sent PCM. A continue-open now first waits for all physical sources to go
  up. The BLE-only path uses a 200-millisecond bounded grace period to absorb a late edge. A second click, cleanup, and
  a reconnect all cancel a pending continue-open, and an old callback cannot leak into a new connection.
- **Live key detection occasionally had no result**: Multiple HID/F5/audio sources would read the one-shot request at the same time
  and then contend for the claim lock. Windows file-share timing could make the lock winner fail to move it, and the loser also return
  failure. The claim lock is now taken exclusively first, and only then is the request read and moved. If writing the result fails, the
  request is restored as far as possible for a later source to retry.
- **About 60 milliseconds after a toggle continue-open, it was closed again**: `fix13` live logs confirmed that after the physical key was released the program
  continued with `MIC_OPEN`, then a new group of legacy F5 down/up appeared and was misjudged as a second
  click, producing an empty session. A 250-millisecond bounded echo guard is now set after a continue-open, and same-source down/up
  pairs are swallowed. A real second click after the guard period still closes normally.
- **A retry handle was lost when PortAudio cleanup failed**: The playback stream clears its internal reference only after `close()` confirms success.
  A close failure keeps the handle for a later cleanup retry.
- **The remote’s release ended the host shortcut about two seconds later than the keyboard**: Live logs showed that the direct HID
  microphone usage had already been released at `20:51:30.109`, but legacy F5 continued to auto-repeat until
  `20:51:31.959` produced an up. The first-round HOLD fix still waited for all repeating sources, and therefore did not
  truly release on the physical release. A direct HID up is now treated as the authoritative release, and KEY_UP is sent immediately.
  A late F5 up and `AudioStopped` only close out, and do not release again.
- **An independent voice-capability probe wrote a date into Notepad**: After the old probe exited the bridge, it did not start the formal bridge’s
  F5 guard, so the RC003 microphone button arrived in the foreground as a native F5. The probe now only temporarily swallows F5 inside its own lifecycle,
  and does not replace it with a host shortcut. When the guard cannot start, diagnostics are stopped, and a capability conclusion is no longer drawn from a
  contaminated operation.
- **A case-bypass of privacy fields**: Device-identifier fields that are forbidden to persist were changed to a case-insensitive check, and
  cannot be bypassed by changing the case of a JSON key name.
- **The working directory was scanned by mistake when the Start-menu environment was missing**: When `APPDATA` or `PROGRAMDATA` does not exist,
  a relative path is no longer resolved to the current working directory, avoiding accidentally starting a shortcut of the same name.

### Changes

- Formal RC003 voice capability was narrowed to physical microphone-button HOLD. Toggle-style shortcuts and actions were removed from the settings UI.
  Other buttons no longer provide a remote voice action. The microphone button can still be changed to an ordinary action.
- Configuration was upgraded to schema 3. Old toggle-style, non-microphone-button voice, and secondary voice configurations are disabled as a whole key, and require
  the user to reselect explicitly. The program will not automatically interpret an old toggle style as press-to-talk. The schema-2 release
  follow-up field is removed on load and save.
- The voice-end path keeps only a standard shortcut release. Physical release and audio stop still serve as end fallbacks for each other. A later
  event does not release the key again, and a second shortcut tap is no longer scheduled.
- Long-press repeat was changed to an action allowlist: direction, Backspace, and volume up/down keep continuous operation. A custom combo
  executes one complete tap per physical press.
- The `--on-request-probe` production entry, implementation modules, and portable start scripts that had already completed their purpose were deleted.
  Protocol constants and `BUG-017` are kept as historical evidence.
- `fix13` and `fix15` once implemented experimental UI such as dual shortcuts and voice on any physical key. Those stage records
  are only for tracing, and have been superseded by this batch’s HOLD-only product boundary.
- Both ordinary microphone mappings and non-microphone voice mappings merge overlapping and late edges by event source, so
  HID tap, Raw Input, and legacy F5 do not execute one physical operation twice. When a hot-load reaches a damaged configuration,
  the old F5 voice-transform snapshot is closed immediately, and it stays fail-closed until the configuration is repaired.
- The settings-page save prompt distinguishes a hot-apply boundary from a restart boundary: key mappings, explicit voice actions, and the two shortcut sets are
  applied on the next input event. The connected device and the audio output endpoint still require a bridge restart.

Automatic verification and candidates:

- This batch’s Qt settings page had 109 passed. Four groups of targeted tests covering configuration, the save model, runtime, and the settings page had
  303 passed and 1 skipped. The complete unittest had 1152 passed and 7 skipped by platform or security condition,
  with exit code 0.
- `compileall`, `pip check`, the PowerShell parser, and `git diff --check` passed. A public-
  boundary scan of 289 files passed.
- A local candidate was built from source commit `90b552e`:
  `RemoteMicRC003-0.1.0-candidate-20260823-hold2`. The directory contains 2062
  files and 320,898,562 bytes, matching the build output file-by-file SHA-256. `--help=0` and
  `--dry-run=0`. The six product QML files match the source and do not contain withdrawn controls. The EXE SHA-256 is
  `AE072B578FFA112F301201D8452C8A8959C656D75977BF00620A5E066819C5FF`.
- The user then asked for a portable ZIP to be made:
  `RemoteMicRC003-0.1.0-candidate-20260823-hold2-portable.zip`, size
  127,255,338 bytes, SHA-256
  `3D9E900195FE99D193D4C324D09D993B1F94146C4821456B62F1EF05527D44FB`.
  After a complete extract there is only one `hold2` version top-level directory, and 2062 files match the local candidate file-by-file
  SHA-256. Making the ZIP is not the same as live functions having already passed.
- The current HOLD-only closeout core targeted tests had 481 passed and 1 skipped by platform condition. The complete
  unittest had 1151 passed and 7 skipped by platform or security condition, with exit code 0.
- `compileall`, `pip check`, the PowerShell parser, and `git diff --check` passed. A public-
  boundary scan of 278 files passed. QML off-screen load and matrix-layout checks are included in the complete tests.
- A local candidate was built from source commit `b74288c`:
  `RemoteMicRC003-0.1.0-candidate-20260822-hold1`. The directory contains 2062
  files, and after copy they match file-by-file SHA-256. The EXE SHA-256 is
  `752AB73FD3A6BF841682C2D41ADDACDE9520F22CBAC438AB19A8EFA8612970C8`.
  The frozen entry had `--help=0` and `--dry-run=0`. The six QML files match the source. Frida Gadget
  and VB-CABLE fixed-resource checks passed. Old On-request special files are zero. This batch did not make an outgoing
  ZIP, and waited for the user to accept the local program first.
- After the user confirmed the local program, a portable ZIP was generated on 2026-08-23:
  `RemoteMicRC003-0.1.0-candidate-20260822-hold1-portable.zip`, size
  127,256,811 bytes, SHA-256
  `9A3A9B09D60B360C3C55F14BBB800AFEB0FE3E5B4C446A985CAD812E024D861D`.
  After a complete extract there is only one version top-level directory, and 2062 files match the candidate directory file-by-file SHA-256.
- Complete tests: 1006 passed, 7 skipped for security or platform reasons, exit code 0.
- Public-boundary scan: 227 files passed. `compileall`, `pip check`, and
  `git diff --check` passed.
- PyInstaller build and frozen-entry checks passed: `--dry-run=0`, `--help=0`, and an invalid
  HID-injection PID entry `=4`.
- `fix9` candidate directory: alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260820-fix9/`.
- `fix9` candidate EXE SHA-256:
  `DB3F49E23F2B6EEB6C51B9B0B45C5A2E1B29EEEA2E8FA97FFB999A49A3E91C28`.
- `fix9` portable ZIP SHA-256:
  `F24AFA07020385276297537E6B3F3F49880A305BC019460D3849778835CC778C`.
  The EXE inside the ZIP was recomputed and matches the candidate directory.
- `fix10` code-fix checkpoint: `eafd203`. Git HEAD at build time: `041c125`.
- `fix10` complete tests: 1090 passed, 7 skipped for security or platform reasons. A public-boundary scan of
  228 files passed. The PyInstaller build passed.
- `fix10` frozen entry: `--dry-run=0`, `--help=0`, and an invalid HID-injection PID `=4`.

- `fix10` candidate directory: alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-fix10/`.
- `fix10` candidate EXE SHA-256:
  `B499B7C665115B128FFAF49F80A9A425B82969157A4F0C6EA2ABCFA784BA15B2`.
- `fix10` portable ZIP SHA-256:
  `69B3F76BB2590C736CFEE6359AADE5EB8848DB2937D7FDC8CDAF404F70708799`.
  The EXE inside the ZIP was recomputed and matches the candidate directory.
- `fix11` microphone-detection isolation code commit: `4d6a0fe`.
- `fix11` complete tests before build: 1093 passed, 7 skipped for security or platform reasons. A public-boundary
  scan of 229 files passed. `compileall`, `pip check`, and `git diff --check` passed.
- `fix11` Git HEAD at build time: `c135991`. The PyInstaller build passed. Frozen entry
  `--dry-run=0`, `--help=0`, and an invalid HID-injection PID `=4`.
- `fix11` candidate directory: alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-fix11/`.
- `fix11` candidate EXE SHA-256:
  `4639AC9942C3D66525ED8EC7457F1EA7562E1B9DBD14ED5E5FD05BB2CB44ED7D`.
- `fix11` portable ZIP SHA-256:
  `DF9F50C4B9F11D703FA65BFE200A52FBD953B7591670FA3AEF89B6C96985127B`.
  The EXE inside the ZIP was recomputed and matches the candidate directory.
- `fix12` physical-release continue-open code commit: `f6ae3c3`. Concurrent detection-claim commit:
  `cfbca35`. Application-wiring tests had 83 passed and 1 skipped for platform reasons. Detection and application-extension
  targeted tests had 90 passed and 1 skipped. Complete tests had 1096 passed and 7 skipped. A public-boundary
  scan of 231 files passed.
- `fix12` Git HEAD at build time: `62b1032`. The PyInstaller build passed. Frozen entry
  `--dry-run=0`, `--help=0`, and an invalid HID-injection PID `=4`.
- `fix12` candidate directory: alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-fix12/`.
- `fix12` candidate EXE SHA-256:
  `7B99267D5E1385408CDBAAE36BA422FAACC43B50F16E47BF3E5EEC8176BB0926`.
- `fix12` portable ZIP SHA-256:
  `D6B9168B728E12FD0D892BD472547007F0A8B5E835F34D35230677E76BF5CBAA`.
  The EXE inside the ZIP was recomputed and matches the candidate directory.
- `fix13` UI code commit: `459a0bd`. Configuration, settings-controller, and QML targeted tests had
  174 passed. Complete tests had 1102 passed and 7 skipped for security or platform reasons. A public-boundary scan of
  231 files passed. `compileall`, `pip check`, and `git diff --check` passed.
- `fix13` Git HEAD at build time: `63b038d`. The PyInstaller build passed. Frozen entry
  `--dry-run=0`, `--help=0`, and an invalid HID-injection PID `=4`.
- `fix13` candidate directory: alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-fix13/`.
- `fix13` candidate EXE SHA-256:
  `DB7C357419DACDC04491C50CF3BD5AFF4353467B30BE3B5E73E5C3012EC34CA6`.
- `fix13` portable ZIP SHA-256:
  `B496F8DEED84DC7D8A2B28E711931EDEC11BC169A93771F56732A6339849D4FE`.
  The EXE inside the ZIP was recomputed and matches the candidate directory. Manual UI and live voice still await retesting.
- `fix14` F5 continue-open echo code commit: `bfd514d`. Application-wiring tests had 84 passed and 1
  skipped for platform reasons. Complete tests had 1103 passed and 7 skipped. A public-boundary scan of 231 files
  passed. `compileall`, `pip check`, and `git diff --check` passed.
- `fix14` Git HEAD at build time: `f5c86b9`. The build-gate public-boundary scan covered 233 files.
  PyInstaller and frozen-entry checks passed.
- `fix14` candidate directory: alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-fix14/`. The EXE SHA-256 is
  `E0E3A7A36D6F07A1E1893E6B2A2750240EE0C78056EE5DC6DCE331227C98D24D`.
- `fix14` portable ZIP SHA-256:
  `59DA357C40BDA873AF7FF06F4CFFFC68D1E5EB56FEC4BE37B3CE3BAA453FCDB5`.
  The EXE inside the ZIP was recomputed and matches the candidate directory. Live retesting remains to be completed.
- `fix15` checkpoint commit `979ed49`, final code commit `eaabde8`. Application-wiring tests had 108
  passed and 1 skipped for platform reasons. Complete tests had 1143 passed and 7 skipped. 1024x720 off-screen
  QML load had 0 warnings. A public-boundary scan of 266 files passed. `compileall`, `pip check`,
  and `git diff --check` passed.
- `fix15` Git HEAD at build time: `8624ceb`. PyInstaller and frozen-entry checks passed,
  `--dry-run=0`, `--help=0`, and an invalid HID-injection PID `=4`.
- `fix15` candidate directory: alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-fix15/`. The EXE SHA-256 is
  `FE9B15C484DCF5E7DCBC2472DA3181587344AB4ABA3F942FC2C972B20475D61D`.
- `fix15` portable ZIP SHA-256:
  `6A24FA1023F5E4C5AC4FFCE68C43B2334286851A69CB7C87E00F1C1E60EF7DF`.
  The EXE inside the ZIP was recomputed and matches the candidate directory. Unified mappings and non-microphone-key voice still await
  live retesting.
- `ui1` global-frame, connection-page, and permissions-page code commit: `addc2b0`. Qt settings targeted tests had
  101 passed. Complete tests run from a clean detached worktree of that commit had 1151 passed and
  7 skipped for security or platform reasons. A public-boundary scan of 137 files passed. `compileall`,
  `pip check`, and `git diff --check` passed. The shared-workspace development-period 1154/7 and
  267-file results included concurrent BLE tests, and are not an authoritative count for the independent UI candidate.
- The `ui1` candidate directory is alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-ui1/`. The EXE SHA-256 is
  `8575F8B3FD273F5CC6915D2F8A9BEA037D0E66E27EF6929AAE15887E6ACB0988`.
  The portable ZIP SHA-256 is
  `9E3D8ECBFD95335720E80DE853E7BCBD97D4AC3D02FCC314FF456580E37EC718`.
  The EXE inside the ZIP matches the directory EXE, and the six frozen QML files match the `addc2b0` source file by file.
  Frozen entry `--dry-run=0`, `--help=0`, and an invalid HID-injection PID `=4`. This UI-only
  candidate does not include the later commit `a189a1c` BLE/audio-stop ordering fix. A later file-by-file review also found
  that it did not include the optional Frida Gadget, so `ui1` is kept only as historical UI evidence and is no longer delivered.
- The corrected merge candidate `ui2` was built from `338d2cb`, and includes the `addc2b0` UI and the `a189a1c`
  audio-stop ordering fix. The build gate had 1154 passed and 7 skipped. A public-boundary scan of 270 files
  passed. PyInstaller and frozen-entry verification passed.
- The `ui2` candidate directory is alongside the source repository,
  `RemoteMicRC003-0.1.0-candidate-20260821-ui2/`. The EXE SHA-256 is
  `03E21A6E28A3205E35A3C039A4BD681658BD0AB261DFD6C8DD3D944173561902`,
  and the portable ZIP SHA-256 is
  `5330E2E668471E60F3AE5CEC1FBCBB172D844DFE1E49C383F8A1F51FC9383B81`.
  Both Frida Gadget and VB-CABLE are present and passed their fixed hashes. The ZIP and directory’s 2067 files match item by item,
  and the frozen QML and license/notes files also match the source. Manual UI and live-voice review remain to be completed.
- On-request special-probe targeted tests had 244 passed. Complete tests had 1171 passed and 7 skipped for security or
  platform condition. A public-boundary scan of 276 files passed. `compileall`, `pip check`, and
  `git diff --check` passed. Real RC003 conclusions still await portable diagnostic-package run results.
- The probe source checkpoint is `dc82e1a`. The portable directory
  `RemoteMicRC003-0.1.0-candidate-20260822-onrequest-probe1/` and the ZIP of the same name
  both contain 2071 files and match file by file. The EXE SHA-256 is
  `B5089C4DA3BFFB6823D680C62F428B95D49D4F14C0D6BF3ACC0001E4DDF1C5E1`,
  and the ZIP SHA-256 is
  `8CE01906978263AB93CFD16A128FE6ACE85DB0C1592885060759773E71A5B059`.
  Frozen `--dry-run=0`. The live probe still awaits being run.
- Separately assembled for configuration and testing on another machine:
  `RemoteMicRC003-0.1.0-candidate-20260822-testkit1/` and a ZIP of the same name. The program body
  was not recompiled. The EXE SHA-256 is the same as `onrequest-probe1`. The package newly added
  `配置与测试说明.md` and regenerated `SHA256SUMS.txt`.
- Both the `testkit1` directory and ZIP contain 2072 files and match file by file. Apart from the added notes and checksum manifest,
  the remaining 2070 files match `onrequest-probe1` file by file. The ZIP SHA-256 is
  `BC7D9FCEDCF2BC438630B5382661111F6669810B691569D5BC4D6973334D9BB0`.
  Frozen `--dry-run=0`. RC003, the voice path, and the special probe on the target computer still await manual testing.
- `testkit1` is kept as old-UI diagnostic history, and is no longer an outgoing package of the current UI. The full-width-matrix source
  commit is `ae3529e`. Qt settings tests had 102 passed. Complete build tests had 1172 passed and 7
  skipped. A public-boundary scan of 276 files passed. PyInstaller and frozen `--dry-run=0`.
- The current outgoing package is
  `RemoteMicRC003-0.1.0-candidate-20260822-matrix1-portable.zip`. Both the directory and the ZIP
  contain 2072 files and match file-by-file SHA-256, with only one same-name version top-level directory. The EXE
  SHA-256 is
  `6252F78F5BD66DF514AB0028966640A3BCB00F83FE58C06D18D73C154338B6A3`,
  and the ZIP SHA-256 is
  `5232C3B6EC0885956FC15EB41833B947F56EA9512B30450262B63E7EBE74E11C`.
  Local manual confirmation showed that the matrix UI displays correctly. Real RC003, voice, and On-request results still await testing.

## [0.1.0-candidate] — 2026-07-31

Tag: `v0.1.0-windows-rc003-candidate.1` (based on `6c33fcc`)

The first Windows RC003 candidate release. This version has completed per-key and
voice-path acceptance on a real RC003 remote (see the README “真机验收” section). CI and automatic builds still cannot
replace live-device verification.

### Added

- **Frida HID tap bypass**: For the Back, volume-up, and
  volume-down missing usages (`0xF1`, `0x80`, `0x81`) that the ordinary Windows input path cannot obtain, the upstream
  `remote-bridge-hub` Frida Gadget WUDFHost tap read is reused, and extended to report
  all of the remote’s keyboard usages, as an input bypass for all ordinary keys. Gadget is an optional
  third-party binary, and is enabled only after it is obtained explicitly (`build/fetch-frida-gadget.ps1`) and its
  fixed SHA-256 is verified.
- **Doubao voice trigger (DoubaoPhysicalizer)**: Injected Right Alt synthetic events were previously
  ignored by the Doubao IME `ImeService` low-level keyboard hook because of the `LLKHF_INJECTED` flag.
  The hook is now attached to the `ImeService.exe` low-level callback, and only for those marked events clears the injected /
  lower-integrity flags and zeros `dwExtraInfo`, so the key shape Doubao sees matches
  a physical Right Alt. The default hold mode is `ralt`, and toggle mode is `ralt+space`.
- **Independent settings-page entry**: `RemoteMicRC003Settings.exe` was separated from the bridge EXE
  (later merged into a single EXE; see below).
- **Key capture/replay tools**: Diagnostic tools such as `src/rc003_key_test.py` and `rc003_key_probe.py`
  passively record a real physical signature and do not execute a mapping action.

### Fixes

- **Ordinary keys double-triggered**: When keys such as direction and OK were pressed, one action was triggered twice.
  The root cause was that the low-level keyboard hook blocked `WM_INPUT` dispatch, so the wait-style scheme of
  “arm first, then swallow the key” was always half a beat late. This was changed so that the independent socket thread of the Frida GATT tap
  arms when an `NtDeviceIoControlFile` report arrives, and the low-level hook matches with zero wait and swallows
  the native key, injecting the mapping action only once. Direction, OK, Home, Menu, TV, Power, Back, and
  the volume keys all passed live testing.
- **F5 voice-key replacement flooded the screen with repeats**: Keyboard auto-repeat while the microphone button was held made the
  “replace with Right Alt” logic fire repeatedly. An already-pressed/already-sent guard was added for the transform, so
  it is sent only once on each real press and release edge.
- **BLE GATT characteristic not found**: After a fix, `ATVV characteristic not found`
  appeared repeatedly. Services and characteristics are now read with `BluetoothCacheMode.UNCACHED`,
  avoiding a stale Windows cached enumeration result.
- **Settings save failed and mappings did not take effect**: The configuration file was changed to a temporary file + fsync +
  `os.replace` atomic write. Qt settings save catches every persist/read-back exception and
  shows the error in the UI. The bridge process hot-loads new key mappings by mtime before a key press, and when on-disk data
  is damaged it keeps the last valid mapping.
- **A black command-line window flashed on start**: Both the bridge-started child process and the packaged runtime’s console child process
  are hidden with `CREATE_NO_WINDOW`.
- **Speech recognition was silent or unstable**: Voice output was changed to output stereo according to endpoint capability and to copy
  channels. A 20 Hz first-order high-pass DC block was added after decoding. Default gain was raised to +10 dB.
  16 kHz → 48 kHz was changed to stateful continuous interpolation (aligned with upstream). Live acceptance: the Doubao IME
  can recognize remote voice.

### Changes

- **Single-EXE behavior**: Merged into the same `RemoteMicRC003.exe`. A double-click (no arguments) or
  `--settings` opens the settings window. `--bridge` starts the bridge process explicitly. Installer/portable-edition
  start shortcuts uniformly use `--bridge`.
- **Atomic settings save**: `save_config` / `save_key_bindings` use an atomic write, and
  do not expose a half-written JSON.
- **Back-key default mapping**: The `delete_backward` (Backspace) semantics are kept. An optional
  “浏览器后退” action was added for the user to bind manually on the settings page.
- Ordinary keys still inject mapping actions through `SendInput`. Voice shortcuts go through physicalized
  Right Alt events. The two are not mixed.

### Known limitations

- Unsigned. The first run triggers a SmartScreen prompt, which is expected behavior.
- Frida Gadget and VB-CABLE are both optional third-party components. When they have not been obtained/installed explicitly,
  missing usages are not guessed or fabricated, and voice has no virtual-microphone route by default.
- The remote has no independent physical mute key. “系统静音” is only an optional manual binding.
- Both installer and portable-edition runtime configuration are written to `%LOCALAPPDATA%\RemoteMic\RC003`.
  Uninstall does not delete it automatically.
