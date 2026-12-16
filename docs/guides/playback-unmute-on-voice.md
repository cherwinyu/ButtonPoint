# Restore playback during voice input

Windows users can enable Restore playback during voice input on the Voice page and use Manage allowlist to add playback application executable names. It addresses a specific playback-muting condition after WeType starts voice input, subject to the eligibility rules below. Once the remote's physical voice button is released, the current session stops attempting playback restoration. The input method may still finish within its own release-tail window. Check enablement and actual on-site restoration separately.

Use the [playback-restoration component](../../apps/windows/rc003/src/motedeck/playback_unmute_component.py), [runtime guard](../../apps/windows/rc003/src/motedeck/playback_unmute_guard.py), and [physical-release tests](../../apps/windows/rc003/tests/test_physical_playback_release.py) to locate the current implementation. The early implementation slice and version-specific verification history are retained below.

## 1. Product semantics

The setting is Restore playback during voice input. Its top-level configuration field is `playback_unmute_on_voice`. New configurations and configurations missing the field use `true`; an explicitly saved `false` remains disabled and is not re-enabled at startup. It is not part of per-device `CONFIG_FIELDS`; all saved devices share it. The switch represents a preference, not component health or the outcome of a particular restoration attempt. Missing, modified, or unloadable components produce warnings; the interface must not present a checked switch as proof of success.

Writes are permitted only after ButtonPoint actually delivers WeType's hold-to-talk hotkey:

1. After physical press, obtain a playback baseline and register callbacks concurrently. Voice retains the configured long-press classification and existing buffering timings, including the 50 ms settle and 300 ms release tail.
2. If subscription is incomplete when classification ends, send the hotkey on its original schedule. Do not call `SetMute` in this round and do not wait.
3. Open the write gate only after the actual `KEY_DOWN` call returns success. Calling the function that opens the gate is not a substitute for that delivery.
4. `NewMute=TRUE` in `OnSimpleVolumeChanged` is only the mute value at callback time. Volume changes while already muted also carry that value. Restore only an audible-to-muted edge relative to the baseline.
5. Respond first to one mute event per round, per session. After the first successful unmute is confirmed by readback, the worker rechecks that same session once about 150 ms later. If the button is still held, the session remains eligible, and it is muted again, unmute at most once more. Do not retry failed writes. Before every write, read the switch and allowlist from the same configuration snapshot. Stop writing if the file is missing, damaged, being replaced, or unrecognized.
6. Any key-release failure, including a previous round's failed `release_pending` or the current `KEY_UP` failure, closes an already-open write gate.
7. Handle only baseline render sessions that belong to a single process, are not system sounds, were originally unmuted with volume above 0, and remain Active. A mute observation at volume 0 records state; a later volume recovery while still muted is not a new edge. If the process name cannot be read at that time, do not substitute the name cached at button press.
8. Leave originally muted, zero-volume, Inactive, cross-process (`GetProcessId` returns `AUDCLNT_S_NO_SINGLE_PROCESS`), and new sessions without an old baseline unchanged.
9. On termination, clear the generation first, unregister sessions next, then release the callback block once. If unregistration returns a negative HRESULT, retain the session control and manager and do not treat unregistration as complete. The callback block may remain until process exit; this path does not automatically reclaim it or call destroy again.

Windows callbacks trigger playback restoration. The post-restoration recheck is a one-shot check, not periodic polling; there is no separate hotkey-delay setting. Event context may be NULL. The callback compares its value before returning instead of putting a raw pointer into a queue. Sessions whose registration failed are not unregistered. Retain session-control and session-manager references until unregistration.

For built-in applications and process filenames, see the [source](../../apps/windows/rc003/src/motedeck/playback_unmute_apps.py). During an on-site speaker-output reproduction, Windows Mixer identified `WWMApp.exe` as the process actually producing WeCom meeting audio. New entries were based on developer documentation, package manifests, and installed filenames; actual playback-session ownership and restoration results still require verification. See allowlist QA for scenario-specific methods and sources.

Voice → Manage allowlist displays built-in entries and allows adding/removing custom entries. Enter filenames ending in `.exe`, such as `my-player.exe`. Matching is case-insensitive and supports Chinese filenames. Custom entries are stored in `playback_unmute_custom_processes` in the local ButtonPoint configuration and apply to all remotes. Added entries take effect from the next hold-to-talk baseline. After removal, subsequent pre-unmute configuration reads exclude the entry. Built-in entries are read-only in the dialog. Shared hosts such as `msedgewebview2.exe` require identification of the actual owning application.

Zero latency is not guaranteed, and a user muting playback again during the observation window cannot be ruled out. Restored meeting audio may play aloud through speakers.

This feature does not change system volume, system default devices, or capture devices, and does not touch the previously reverted fixed binding. It does not unmute the microphone.

When disabled, the runtime must not create a thread for this feature. Settings only saves the Boolean and does not create that thread itself.

## 2. What this slice implemented

- `config.py`: enabled for new configurations or a missing key; explicitly saved `false` stays disabled. `yes` / `on` / `1` are enabled; `false` / `no` / `off` / `0` and unrecognized values stay disabled.
- [`qt_settings_controller.py`](../../apps/windows/rc003/src/motedeck/qt_settings_controller.py): `playbackUnmuteOnVoice` and `setPlaybackUnmuteOnVoice`. Saving uses the existing voice-configuration write path and retains other voice keys, hotkeys, and endpoint names in the same file.
- `VoicePage.qml`: one `CompactSwitch` in the voice-button area. Existing scroll clipping (`clip`, bottom spacing, and a single column for short windows) and Enter-to-save mouse-speed drafts are preserved.
- Configuration round trips, field-preserving saves, interface contracts, and offscreen scroll checks.
- Third-party notices, the full MIT license, and notice-check markers.

## 3. Integrated runtime

After the interface slice landed, the core paths were connected:

- `playback_unmute_guard.py` owns generation, the write gate, and the recheck deadline.
- `playback_unmute_sink.c` provides callbacks that do not enter Python. Its Linux ELF self-test checks only queues, references, and context comparison; it cannot substitute for Win64 ABI verification.
- [`app_voice_capture.py`](../../apps/windows/rc003/src/motedeck/app_voice_capture.py) starts preparation on press in the WeType hotkey path and opens the write gate only after `apply` succeeds.
- `voice_playback_session_windows.py` adds render subscriptions. Existing `PlaybackMuteGuard` still handles only this process's own playback sessions.
- A manually runnable probe is at `apps/windows/rc003/probe/playback_unmute_event_probe.py`. On non-Windows systems it exits with code 2; that is not a pass.

## 4. What the interface slice did not do at that time

Configuration, the settings bridge, and the Voice-page switch merged before the core. That slice alone did not implement COM callbacks. The preceding section describes the integrated runtime.

## 5. Reference source, not bundled scripts

The eligibility policy references [wetype-audio-guard](https://github.com/epanodos/wetype-audio-guard), pinned to commit `128b90ca7beb6bbee1ff9b7495f0afef9a6255c3`, MIT, Copyright (c) 2026 epanodos. The full license is in `THIRD_PARTY_LICENSES/wetype-audio-guard/LICENSE.txt`.

That commit's public `Guard.ps1` / `CoreAudio.cs` handles only Chrome and Edge and polls every 100 ms. This repository neither bundles nor runs those scripts. The implementation is independent event-driven native Windows code plus Python; it borrows only the eligibility rule of restoring a session that was previously audible.

The repository remains licensed `GPL-3.0-only`; the MIT reference does not change that.

## 6. Distribution and the two startup paths

Source, probe, tests, licenses, `playback_unmute_sink.c`, the verified AMD64 DLL, and its manifest are present after cloning. The application does not download or compile them at runtime. If the component is missing or mismatches the manifest, the switch still represents only a preference: playback restoration fails closed, voice-button behavior retains its original logic, and component unavailability is logged.

Maintainers can cross-compile the same source with `python build/rebuild-playback-unmute-sink.py`. This is not a user startup step. `prepare-cython-core.py` includes the already-verified DLL in staging and stops if verification fails. The PyInstaller spec also stops on failed verification; it neither silently skips missing files nor downloads replacements.

Source-run processes load it by absolute path and resolve dependencies only from System32. Do not put the DLL only in `src/build`.

## 7. Coverage boundaries

The armed path is the WeType hotkey on the remote's microphone button, including long presses when Short press switches mode is enabled. Short presses still only switch modes; they send no hotkey and do not unmute.

These paths still call `apply` directly, do not open the playback-restoration write gate, and retain their original button behavior:

- Plugin voice's hotkey fallback when plugin audio is unavailable.
- An extra voice key assigned to a non-microphone button in mode 2, including its second latching tap.
- The second tap of a latched microphone-button session.

Installer and portable packages include compiled artifacts and the complete licenses in `THIRD_PARTY_LICENSES/`.

## 8. Verification status

On-site Windows logs recorded a playback-listener initialization failure. After repair, automated tests loaded the actual DLL on Windows and passed simulated events. An on-site read-only check also registered a playback listener for `WWMApp.exe`, received the mute notification after input-method startup, and unregistered successfully. After restarting ButtonPoint 0.4.2, an on-site hold of the remote's microphone button produced a successful-restoration runtime log, and Mixer subsequently showed WeCom meeting playback unmuted. Actual listening results were confirmed by the user.

In later retesting, some voice-hotkey deliveries left the playback listener without permission to restore, keeping WeCom meeting audio muted for about 2.3–3.1 seconds. In 0.4.3, when a single gesture transfers from the audio-start event to the physical button, current playback-restoration ownership transfers to that button while retaining the baseline captured before hotkey delivery. If the button is already released at takeover, that listener closes. Simulated checks cover both cases.

Version 0.4.4 automated tests used the actual Windows callback DLL and wait events to verify the one-shot recheck. Playback sessions were simulated, covering repeated muting, release, switch disablement, and changed session identity. Actual listening through WeCom speakers awaits a retest of this version.

Other browsers and players, and the supplied manual-probe entry point, remain unverified.

Offscreen Qt checks only whether a short Settings page can scroll to the switch. It is neither a real-device test nor an audio-behavior test.
