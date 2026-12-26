# ButtonPoint private runtime and mouse control

ButtonPoint is derived from MoteDeck and uses an existing local Mousemaster installation for pointer movement.

## Running

Start Settings using the [Windows source-run guide](run-from-source.md). For experimental Linux support and acceptance boundaries, see the [Linux notes](../../apps/windows/rc003/LINUX.md).

## Unexpected desktop exits

Open the ButtonPoint log directory from Settings, or find `app.log` under `%LOCALAPPDATA%\ClickPilot\logs`. Search for `desktop_lifecycle` in `app.log` and its numbered backups. Use `run_id` and `pid` to follow one run. Window visibility changes, requests to fully exit from the UI or maintenance, Windows session-end requests, Qt event-loop exit codes, and Python exceptions are recorded separately. Exception entries contain the type and up to six ButtonPoint code locations.

If ButtonPoint disappears, reopen it from the same Windows session. A `previous_run` entry with `previous_outcome=missing_exit_record` identifies a run that did not finish its exit logging. It carries that run's PID, version, last recorded stage, and last-seen UTC time. While the UI event loop is healthy, ButtonPoint updates this time once a minute without adding log lines. Use the PID and time to correlate an abrupt exit with Windows application events. The last-seen time is a lower bound on when the previous run disappeared, and a missing exit record alone cannot identify a native crash, forced termination, or power loss.

A successful terminal marker stays in the session's log directory until the next run. Check `previous_build` (source or frozen), `previous_parent_pid` and the run ID before correlating another process's exit. Look for `marker_write_failed` and `marker_write_recovered` with the last successful marker time. If both the marker and logging fail, the final event may be unavailable.

## Configuration isolation

- Hide taskbar icon in Settings → General controls the main-window icon on the bottom taskbar, takes effect immediately, and is saved. The notification-area tray icon remains available to restore the window. The existing Keep in tray after closing window switch is unchanged: enabled means closing only hides the window; disabled means a full application exit.
- The interface, window, taskbar, tray, and About page always use ButtonPoint branding; upstream icon selection is unavailable. The legacy `brand_icon_mode` field is read only for compatibility and no longer affects display. Project/help entries point to the ButtonPoint repository; source attribution and licenses remain intact.
- Official configuration may be in `%LOCALAPPDATA%\RemoteMic\RC003` or, in newer versions, `%LOCALAPPDATA%\MoteDeck`. This build writes to `%LOCALAPPDATA%\ClickPilot`. On first start, it copies only missing files from the old private directory `%LOCALAPPDATA%\MoteDeckMouseControlPrivate\RC003`, preserving old data without overwriting new files. Links are rejected; failure stops startup and allows a retry. Official directories are not imported automatically.
- The startup entry uses `MoteDeckMouseControlPrivate` and does not modify `RemoteMicRC003`. This is ButtonPoint's own Start with Windows setting, unrelated to Mousemaster.
- Single-instance mutexes use a separate set of names. If official MoteDeck is still running, this build refuses to start the remote service.
- New installations default to initial speed 400, maximum speed 3000, and acceleration 1300 (corrected by the user on 2026-11-19; old factory defaults had maximum speed and acceleration reversed). Restore defaults on the mouse-control page resets only these three speed values and saves immediately; it does not change the executable path or Start with this application setting. Updates do not overwrite saved user speeds.
- New installations default to Right Ctrl (`rctrl`) for the voice hotkey. Explicitly saved hotkeys, including an empty value, survive updates; the new default applies only when the field is missing. When no hotkey is recorded and its source is empty, per-computer WeType hotkey autodetection remains available. Manual entry sets `voice_hotkey_source=manual` and is not overwritten by autodetection.
- New installations give direction buttons and OK a per-button double-press window of 200 ms; the global double-press window remains 250 ms. Saved per-button overrides, including an empty table, survive updates.

## Remote auto-connection and mouse integration

- During normal ButtonPoint operation, a supported remote selected on the Devices page automatically starts its service. If the remote is off or asleep, the service waits for a connection in the background. Selecting and saving a device for the first time also starts the service automatically. Start with Windows controls whether ButtonPoint opens at sign-in.
- Mouse control prepares alongside the remote service. Once the service's input-channel takeover is ready, Mousemaster starts automatically; button reception need not wait for mouse startup. If no executable path is saved, ButtonPoint uses the single Mousemaster installation found in common locations. If none or multiple are found, the mouse page asks for a selection; saving the path resumes startup automatically.
- The remote service and Mousemaster on the Devices page use matching on/off switches. An enabled/disabled label beside the switch is separate from the card's actual connection/runtime status. Disabling the remote service requires confirmation and pauses buttons, voice, and mouse control. Cancellation or a failed stop leaves the switch on; it turns off only after a successful stop and can be re-enabled to resume. Reconnect, Restart service, and Reauthorize buttons remain available for exceptional conditions. The Mousemaster switch controls mouse integration for the current session. Use the Pointer page to change paths/speeds or for an emergency stop. Existing protections still handle damaged configuration, development isolation, and ownership by the official application.

## Bluetooth connection troubleshooting

The remote service on the Devices page records local pairing state, actual Bluetooth connection, and GATT query results separately. Bluetooth communication is healthy only when the actual connection and service communication are ready. A Windows pairing record or cached GATT service does not prove the remote is currently connected to this computer. If paired but disconnected, wake the remote and check whether it has prioritized another computer (for example MB4) or a TV. After confirming, disconnect it there, then select Reconnect. This computer cannot directly observe another host's connection; it presents that only as a possible cause and does not automatically interpret `UNREACHABLE` as connected elsewhere. Connected-but-GATT-failed and access-denied conditions have separate messages. These observations are stored in `bluetooth_connection` in the current runtime state and included in the diagnostic report's connection context.

## Actual D-pad actions

| State | Single press | Double press | Long press |
| --- | --- | --- | --- |
| Mouse control owns input and the button uses its default direction | Move the pointer one step | Send the corresponding keyboard arrow, e.g. Up | Move the pointer continuously |
| Mouse control does not own input | Use the selected button scheme | Use the selected button scheme | Use the selected button scheme; default direction buttons can repeat while held |

The three cells in the button overview and edit drawer refresh with engine state. While mouse control is active, they show pointer movement / keyboard Up / continuous movement; after stopping or losing input ownership, they show the scheme's actions. The original scheme remains editable and saveable. Direction buttons whose single-press action was changed continue using that scheme. If single press retains the default direction but extra double/long-press actions exist, the card lists both mouse-mode and custom actions. Double presses retain that button's millisecond interval. Current direction bindings survive state switches; the existing migration still restores temporary F13–F16 bindings left by early versions. Physical keyboard arrows work normally.

## Button component (Frida Gadget)

The source tree does not commit `frida-gadget-17.15.3-windows-x86_64.dll.xz` (see `apps/windows/rc003/.gitignore`). Do not copy it from the official installation directory or `C:\Program Files\RemoteMic`. In `apps/windows/rc003`, use the supplied script to fetch and verify it:

```powershell
powershell -ExecutionPolicy Bypass -File .\build\fetch-frida-gadget.ps1
```

The default destination is `src\motedeck\frida_assets\frida-gadget-17.15.3-windows-x86_64.dll.xz`. The script downloads the [Frida release asset](https://github.com/frida/frida/releases/download/17.15.3/frida-gadget-17.15.3-windows-x86_64.dll.xz). Its SHA256 must be `B566D70189B6D551AD8F4E0BEA24DE08A3D4C0F559BB35B2BDB67D45182240C2`. The runtime verifies the decompressed DLL again against `6fca4007b2284c765a6c15c967a741f536b5865bf83867326a54029a3b752748`. The script refuses to retain a file with a mismatching hash.

If the file is missing or its hash is wrong, Button reception on the Devices page reports a missing/unverified or incomplete button component (`hid_tap_state=unavailable_gadget_not_verified`). With private configuration enabled, installation fails before registering scheduled tasks and does not write official tasks.

## HID installation isolation

The desktop entry point and elevated-helper launcher both enable private configuration. In that mode, the scheduled-task prefix is `\MoteDeckMouseControlPrivate-HidTap-`, the operation mutex is `Global\MoteDeckMouseControlPrivate_HidHelperOperation`, the installation directory is `Program Files\MoteDeckMouseControlPrivate\RC003\`, and the helper filename is `MoteDeckMouseControlPrivateHidHelper.exe`.

Private processes do not register or delete `\RemoteMicRC003-HidTap-` or `\RemoteMic\RC003\HidTapInjector`, and do not write the HID runtime to `%LOCALAPPDATA%\RemoteMic`, `%LOCALAPPDATA%\MoteDeck`, or `C:\Program Files\RemoteMic`.

## Packaging

When hosted-platform verification is needed, choose a workflow using the [CI checkpoint rules](../../apps/windows/rc003/VALIDATION-AND-DELIVERY.md#github-hosted-ci-trigger-points). For artifact entry points and delivery restrictions, see [RC003 builds and releases](../development/packaging-and-release.md).

## Pinned upstream and startup compatibility

The actual implementation uses the `motedeck` package. Legacy `ovb_rc003` is only a forwarding entry point and holds no second runtime state. Application auto-update and rescue-installation code and entry points have been removed; official installers must not overwrite private customizations. Vokie uses only manual installation of this repository's private plugin. Discovery files support both old and new private configuration roots without accessing official discovery directories. Configuration-root migration does not rename existing private startup entries, mutexes, or protected HID tasks: these retain their ownership to avoid losing control of leftover resources.
