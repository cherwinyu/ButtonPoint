# RC003 Windows user guide

[ButtonPoint documentation index](../../../docs/README.md) · [Run from source](../../../docs/guides/run-from-source.md) · [Development and maintenance](../../../docs/development/README.md)

ButtonPoint turns the Xiaomi Bluetooth Remote 2 Pro (RC003) into a Windows remote button and voice-input device.

- **Current distribution (source-only):** ButtonPoint does not yet publish public binary installers on GitHub Releases. Start from the [Windows source-run guide](../../../docs/guides/run-from-source.md), review [First use](../../../docs/guides/first-use.md), and check [ButtonPoint runtime and data directories](../../../docs/guides/private-mouse-control.md).
- **Requirements:** 64-bit Windows 10 1809 or later.
- **Upstream reference:** ButtonPoint is derived from [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck). Upstream official MoteDeck release notes and installer instructions are kept at the bottom of this page for reference only.

> **Experimental Linux support:** native Linux backends are under development. Hardware RC003, evdev/uinput, complete Linux IME text insertion, desktop parity, and end-to-end latency are **not accepted yet**. Automated tests passing does not mean full Linux compatibility. See [LINUX.md](LINUX.md) for installation, prerequisites and open release gates. Windows remains a separate backend.

## First use

### 1. Pair the remote in Windows

First open Windows Settings → Bluetooth & devices, put the remote into pairing mode, and complete pairing.

On Xiaomi Bluetooth Remote 2 Pro, hold Home and Menu together to enter pairing mode.

### 2. Select a device in ButtonPoint

1. Open the Devices page and select Select device.
2. Select the remote just paired, then select Use this device.
3. Wait for automatic connection, and follow the page prompts for yellow or red status.
4. After the status shows connected, press a direction button or OK once to confirm that buttons work.

The application remembers the selected remote. When switching devices, it first stops the current buttons and recording, then connects the new device.

### 3. Configure buttons

Open the Buttons page, select a physical button, then set single-press, double-press, or long-press actions. Selecting Done saves automatically.

- Direction, confirm, back, volume, paging, shortcuts, and Quicker actions can be configured from the interface options.
- A long-press action fires only once; ordinary actions that allow continuous execution repeat while the button is held.
- Default mode 1 uses the remote microphone. Hold the physical microphone button to speak; mode 1 voice actions on other buttons do not take effect. To trigger voice from another remote button, set that voice key to mode 2 on the Voice page, choose the local microphone, then bind that voice action on the Buttons page. Mode 2 captures the local microphone.
- When button reception needs an administrator component, the application shows a one-time UAC prompt. If it is cancelled, custom mappings will not take effect; return to the Devices page to re-enable or repair.

#### Mouse long-press and profile management

- The Long press column adds mouse left, right, X1, and X2 long-press actions. After about 0.55 seconds of hold, the mouse button stays down and is released when the remote is released. These four items do not appear in the single-press or double-press columns. Ordinary long-press actions still fire only once. Disconnect, service stop, device switch, and exit reuse input cleanup; retry responsibility is retained when a release is unconfirmed.
- The top of the Buttons page is an application bar (modeled after Logi Options+): the first item is always Global, then one item for each saved application, and a trailing + to add an application. Selecting an item immediately switches the button list below to that profile; there is no extra Apply configuration step. Edits on the Buttons page save automatically for the current profile.
- Applications on the bar can be dragged left or right; the new order is saved on release.
- An application profile stores only overridden buttons; buttons that are not overridden fall back to the global mapping. At runtime, the profile switches automatically by foreground process name (case-insensitive exact match). A switch shortcut can also be set on a profile. The currently effective profile is marked with a check on the bar. By default only button mappings switch; voice and audio settings are unchanged.
- The Global item represents the current `key_bindings.json`. It does not save a second runtime configuration, cannot be renamed or deleted, and can be copied or exported.
- Whole configuration, next to Restore built-in defaults, opens the export/import panel: it packs global buttons and all application profiles into one file for whole-machine migration. Import replaces global buttons and all application profiles and updates button settings immediately. The export location is chosen by the user and must not overwrite the application data directory.
- A profile includes only the current model and can be shared by devices of the same model. It stores only single-press, double-press, and long-press actions and notes, not device identity, pairing, real button-detection results, or voice and audio settings.
- Deleting an application requires confirmation and deletes only that profile; global buttons and other profiles are unchanged. If the currently effective profile is deleted, the effective mark returns to Global. Copy or rename prompts for a new name on a conflict. Import appends a number on a duplicate name and does not overwrite an existing profile.
- When the current mapping contains old actions that need adjustment, the application bar, existing profile management, and import of a valid configuration remain available. Finish the adjustment and save it on the Buttons page before copy/export. If a save succeeded but the list did not refresh, the UI prompts you to reopen the panel to inspect it, and does not report a successful save as a failure.
- The default data file is `%LOCALAPPDATA%\ClickPilot\app_profiles.json`. It does not replace the existing `config.json` or `key_bindings.json`. The export location is chosen by the user; the exported JSON can be used for backup and import, and must not overwrite the application data directory. Development isolation sessions still use their own data root.

The profile library and export formats are defined by [app_profiles.py](src/motedeck/app_profiles.py). The current `app_profiles.json` format is version 6 and can read versions 4 and 5. The older `mapping_presets.json` (versions 1–3) is migrated on first read, and the original file is kept as a backup. A single-profile export is format version 3; a whole-library export is format version 2. The profile library is user data, is not included in Git or the application package, and is not cleaned automatically when restoring built-in defaults or deleting other profiles. An unknown version or a damaged file produces a clear error and leaves the original file in place.

### 4. Configure voice

To send remote audio into Sogou, WeType, Doubao, or Chatterfly, install and configure VB-CABLE:

1. Open the Voice page, select Install audio, and restart the computer after following the prompts.
2. In ButtonPoint, set the output endpoint to `CABLE Input — Windows WASAPI`; if WASAPI is unavailable, `Windows DirectSound` may be used.
3. In the input method's microphone settings, select `CABLE Output`.
4. In ButtonPoint, select the voice application, then refresh or manually enter that input method's voice shortcut. Chatterfly uses the Voice input shortcut in its settings; the first selection does not inherit another input method's shortcut. Chatterfly's shortcut is read automatically from its user configuration. A saved manual value is replaced only after Refresh is selected. When there are multiple account configurations, the feature is disabled, or the read fails, the previous value is kept. Automatic values for Sogou, Doubao, and Chatterfly are reread when switching devices, switching recording mode, or entering the Voice page; if the application is currently busy, the reread is completed after it is idle, and manual values stay unchanged. WeType still requires an explicit refresh and does not open the settings window automatically. Avoid combinations already used by the system or other software.
5. First test this shortcut with the physical keyboard in Notepad, and confirm that the input method can start capture and insert text normally.
6. Keep the caret in a text field, then test again with the remote's microphone button.

When a Xiaomi Remote 2 Pro is used with WeType, select Try a phrase from Devices → Voice application setup wizard → WeType. Hold the microphone button and speak in a blank field in Notepad or the target application, wait for text to appear after release, then return and select Seen voice text. The check reports how far the microphone button, shortcut, and audio each progressed. The trial result is used only in the current configuration window.

On the Voice page you can set Restore playback during voice input and its allowlist. Default switch values, the physical-release boundary, handling of already-muted sessions, and version-specific verification records are all in [Restore playback during voice input](../../../docs/guides/playback-unmute-on-voice.md).

`CABLE Input` is the side ButtonPoint writes audio to, and `CABLE Output` is the side the input method reads as a microphone. The directions cannot be swapped. Do not select `Windows WDM-KS`.

Xiaomi remotes use a hold-to-talk model: hold to speak, release to end.

Chatterfly uses its existing recording start/end entry points. The Xiaomi hold operation stays as it is, and an already-running recording is not started again. Remote audio is forwarded only after the bubble appears, and the bubble should disappear when it ends. The voice shortcut can still be read and entered for keyboard comparison, but it is no longer a prerequisite for remote activation.

Each voice key can have its own recording gain: Auto normalizes to the peak of that recording, and the slider has no effect after Auto is selected. With Auto off, seven manual steps from −3 to +3 are used, where 0 means no adjustment.

During hold-to-talk recording that uses a shortcut, the voice shortcut stays held until the microphone button is released. Avoid combinations already used by Windows or other software, and do not operate other keys or the mouse during recording.

## Everyday use

- Closing the Settings window hides it to the notification area by default; the remote service keeps running.
- To end the application fully, right-click the notification-area icon and choose Exit completely.
- To connect automatically after sign-in, enable Start with Windows on the Settings page. See [remote service and mouse integration](../../../docs/guides/private-mouse-control.md#remote-auto-connection-and-mouse-integration).
- When the service disconnects, follow Immediate reconnect or Reconnect on the Devices page first; do not repeatedly start multiple applications.
- ButtonPoint is developed against a pinned upstream baseline. Application auto-update, official-installer download, and rescue installation have been removed.
- Do not overwrite ButtonPoint with an official installer. The private Vokie plugin is installed only manually from this repository.

## FAQ

### Paired, but missing from the device list

Confirm that the remote is still visible in Windows Bluetooth settings, then select Refresh in the Select device window. The application lists only supported models. When several similar devices exist, an explicit selection is required; the application will not guess.

### Default direction buttons work, custom mappings do not

Check Button reception status on the Devices page. If it reports a permission or administrator-component problem, repair it from the page entry and confirm UAC. If it clearly says a computer restart is required, save your work and restart Windows.

### The input method shows a bubble, but there is no sound

Check that ButtonPoint has selected `CABLE Input` and that the input method microphone has selected `CABLE Output`, then run Check virtual audio device. Selecting the two sides in reverse, or selecting the same endpoint for both, will fail.

### The remote's voice button does not activate the input method

First test the input method shortcut with the physical keyboard in the same text field. If the physical keyboard also cannot activate it, fix the input method settings or a shortcut conflict first. If the physical keyboard works and the remote fails, then check that the mode and shortcut saved in ButtonPoint match.

When using WeChat IME (WeType) with per-app virtual-microphone routing, WeType must also be the currently active Windows input method in the target editor (switch with `Win + Space` if needed) so `wetype_update.exe` is running. Otherwise Windows `AudioPolicyConfig` rejects capture routing with `HRESULT 0x80070057` (`wetype_ime_inactive` / `voice_route_unavailable`); see [WeType capture route troubleshooting](../../../docs/guides/first-use.md#wetype-capture-route-unavailable-voice_route_unavailable--wetype_ime_inactive).

### WeChat reports “sound received, WeType capture not confirmed”

The prompt “已收到声音，未确认微信开麦” means ButtonPoint received remote audio but could not confirm that WeType started recording in this round. It does not mean WeType startup definitely failed. If text appears normally, no action is needed. If there is no text, release the voice button and hold it again. While it is held, the application will not release and repress on its own merely because capture status cannot be queried.

### WeType becomes slow after running for a while

If both typing and voice activation become slow, follow the [input-method switching comparison steps](../../../docs/guides/first-use.md#wetype-becomes-slow-after-running-for-a-while).

If you continue speaking immediately after releasing a long utterance and the screen already shows “正在缓存语音” (buffering voice), keep speaking and release when finished. With [long-utterance continuation buffering](../../../plugins/WeTypeAutoContinuation/README.md) enabled, ButtonPoint confirms WeType capture and delivers the buffered audio from the start of the utterance. Windows packages include the microphone probe, and the Voice page keeps the on/off switch.

### Doubao or WeChat behaves differently in a remote-control window

Some remote-control windows affect the input-method bubble or on-screen text. Verify first in local Notepad, then decide whether it is a remote-software compatibility issue.

### Still unable to locate the issue

In Settings → Diagnostic logs, select Diagnostic summary, preview it first, then copy it if needed. The summary provides the version, remote model, voice-profile category, endpoint type, and recent voice status. Use Export logs when detailed records are needed.

When diagnostic recording is on, `voice_pipeline_edge` stores the previous round's occupancy, pending-release shortcut, release retries, and audio/pre-roll state at the moment the voice button arrives. `voice_host_observation` / `voice_host_summary` correlate consecutive-round numbers, the previous-round key-up time and interval, the activity state of WeType's existing capture sessions, and character-count changes in the input field within 15 seconds after release. Diagnostics sample about every 500 ms on an independent thread; a slow query does not block button handling or log writes. Observation lasts at most 150 seconds while held and 15 seconds after release; a new round clearly ends the old observation window.

Capture-session activity only proves that the WeChat process opened a recording stream, not that recognition succeeded. WeType settings and the recording window share a window class, so ordinary window visibility is not recorded directly as “voice bubble started successfully.” Input detection counts characters only in non-password Edit controls of the current target process. It does not read text, the clipboard, recordings, or recognized content. Unsupported controls, a focus change, a query failure, or missing evidence remain unknown. A character-count change does not infer a source, and a same-length replacement may not be detected. The original `voice_runtime_state=success` is a transport-completion state. New records are explicitly marked `transport_only` and must not be treated as successful WeType startup or on-screen text.

Application logs retain 8 MiB × 8 files (including the current file). Detailed diagnostics retain 8 MiB × 16 files, about 192 MiB in total. Export includes these retained files and no longer truncates each file to 512 KiB. When capacity is full, the oldest records are overwritten in order. The number of days covered depends on actual log volume and is not a fixed number of days. The observation threads above do not start when diagnostics are off.

On the Devices page, select Export logs and provide the ZIP together with the approximate time of the problem, the remote model, and the selected input method. The export does not include recordings, typed content, or user configuration. Open log location is next to Export logs and opens the local log folder directly. Both entries remain available after diagnostic recording is turned off. If export encounters file rotation or change, it rereads once. If the files are still changing, a read fails, a file is truncated, or the current writer reports lost records, it reports that some logs are incomplete and marks that in the package notes.

## Configuration, logs, and uninstall

The private Windows build stores configuration in `%LOCALAPPDATA%\ClickPilot` and logs in `%LOCALAPPDATA%\ClickPilot\logs`. You can also select Open log location on the Devices page. Development isolation sessions use a separate directory.

Deleting the source or application folder does not automatically delete this data. If Start with Windows was enabled, turn that option off on the Settings page before moving or deleting the application. When ButtonPoint settings truly need to be cleared, first exit ButtonPoint completely and confirm that the target is its private configuration directory. Keep the official MoteDeck installation directory and data directory.

## Current limitations

- Supported scope differs between stable and test releases; read the version notes on the download page before downloading.
- The application is unsigned. Managed company computers may block UAC, the button component, or virtual-audio installation.
- The administrator button component requires the currently signed-in account itself to belong to the Administrators group.
- Games or anti-cheat software may treat simulated keys as automation; follow the target software's rules.
- An input method's networking, recognition results, and text polishing are decided by the input method itself.

## Privacy and third-party components

ButtonPoint does not upload remote addresses, button records, recordings, or personal data to a project server. Configuration and logs are stored locally. Whether the selected input method uses the network is decided by the input method itself.

VB-CABLE is independent donationware from VB-Audio. Code and third-party notes are in [`ATTRIBUTION.md`](ATTRIBUTION.md), the repository-root [`THIRD_PARTY_NOTICES.md`](../../../THIRD_PARTY_NOTICES.md), and [`ASSET_LICENSES.md`](../../../ASSET_LICENSES.md).

<details>
<summary>Source-run and maintenance entry points</summary>

Source development continues only along the public `main` branch, with version numbers incrementing continuously. Before starting work on the latest stable release, first verify the current official GitHub Release, remote `main`, and the current source version. Do not use an old development branch or an old source worktree. The desktop MoteDeck development shortcut is created or updated only by running `.\build\install-dev-shortcut.ps1` from the official main directory, and the shortcut target, working directory, and version shown in the opened window must be checked.

After double-clicking the development shortcut, the Xiaomi service requests administrator rights as needed for a short-lived background process. Confirm the Windows authorization prompt when it appears; do not open the entire interface as administrator. If authorization is cancelled or not obtained, the Devices page shows Reauthorize; select it to request again. The application will not automatically loop the request or repeatedly require a service restart.

A copy of an older official package retained in the current build directory is for local use only. It is not source or a new build result, is not in Git, and is not re-uploaded. Remove this copy after a later official package replaces it.

In Windows PowerShell in this directory, run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
.\.venv\Scripts\python.exe -m motedeck --settings
```

Run tests:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -p 'test_*.py' -v
```

Before analyzing user logs, run the read-only audit entry point on a development machine:

```powershell
.\.venv\Scripts\python.exe -B .\scripts\audit_log_bundle.py '<full-path-to-log-bundle.zip>'
```

The tool checks the entire ZIP's file list and integrity. By default it first outputs the latest-round candidate range, related runs, cross-file reading positions, and a historical summary. Add `--all-history` only to expand the complete history index. When a feedback time is already known, use `--since '2026-09-28T22:50:00' --until '2026-09-28T23:00:00'`. `--version` can specify the full application version, and `--device` a short device id. Times without a zone are treated as the log's local time; times with a zone are converted using the export manifest's time zone, and no zone is guessed if the manifest is missing. Runs that overlap the window keep their complete start and end plus start/exit context, and preceding and following retries in the same candidate round are filled in. The original window, runs inside the window, and filled-in runs are listed separately. An expanded range is clearly labeled inferred. Runs of a different version, a known different device, or more than 30 minutes apart are not automatically included. Device association uses only same-version records from before the run started and within the same application launch; the launch boundary allows a 1 ms formatting-precision difference, and there is no time tolerance after the run starts. Association is still a clue and must not impersonate an identity directly confirmed by the run. When there is no matching record, the device cannot be bound, or the context contains other runs, that is stated clearly. When filtering by device, a newer run of unknown ownership is still kept and is not excluded because a neighboring run belongs to another device. If the filter result is earlier than the latest run, the older scope is clearly flagged. When no time is specified, a candidate range of the most recent continuous runs is proposed using the same version, device clues, and a run gap of at most 30 minutes. That interval is only a locating rule; output is always labeled inferred, must not be treated as user confirmation, and must not be used to skip related prior causes. When reading, first verify this scope, then read the complete related process. Look up older records as needed; checking the whole package is not the same as rereading all history. The tool does not automatically determine a root cause and does not require the user to run it. The output includes diagnostic metadata and is for temporary use on a development machine. If it must be kept, place it in the repository-ignored `.build/log-audit/` directory, and it may be cleaned after verification conclusions are written into `TESTING.md`. The script is maintained with the source and is not part of the application packaging entry point. It does not extract archives or change user files or devices.

Before producing artifacts, check private build entry points and delivery constraints using [RC003 builds and releases](../../../docs/development/packaging-and-release.md).

Maintenance material:

- [Current maintenance and historical evidence](MAINTENANCE.md)
- [Test queue and acceptance results](TESTING.md)
- [Windows architecture ledger](WINDOWS-ARCHITECTURE-LEDGER.md)
- [Performance records](PERFORMANCE.md)
- [Windows verification rules](VALIDATION-AND-DELIVERY.md)
- [Version history](CHANGELOG.md)

</details>


## Upstream official MoteDeck download and installation (reference)

This section applies to upstream official MoteDeck releases only — **not** to ButtonPoint. ButtonPoint currently runs from source in this repository (`cherwinyu/ButtonPoint`); see [Run from source](../../../docs/guides/run-from-source.md).

- Upstream repository: [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) · [Upstream Releases](https://github.com/HZDavy/MoteDeck/releases)
- Requirements: 64-bit Windows 10 1809 or later.
- Upstream stable and test releases provide unsigned Windows installers through GitHub Releases; attachment names, checksum lists, and version notes follow each upstream release page.
- Run `MoteDeckSetup-<version>-unsigned.exe` and follow the prompts to install into the current-user directory `%LOCALAPPDATA%\MoteDeck`, and to create Start Menu and desktop shortcuts.
- Uninstall: Windows Settings → Apps → MoteDeck → Uninstall, or the Start Menu uninstall entry. Upstream MoteDeck configuration, logs, and recordings remain in `%LOCALAPPDATA%\RemoteMic\RC003`; delete them manually for a complete cleanup.
- Upstream builds are unsigned, so the first launch may show a Windows SmartScreen prompt. Download from the [upstream release page](https://github.com/HZDavy/MoteDeck/releases) and verify the installer against `SHA256SUMS.txt` from the same release.
- If an older version is running, first choose Exit completely from the notification-area icon, then run the new installer.

Verify the hash:

```powershell
Get-FileHash -Algorithm SHA256 .\MoteDeckSetup-<version>-unsigned.exe
```

The output hash must match the same filename in `SHA256SUMS.txt` exactly.
