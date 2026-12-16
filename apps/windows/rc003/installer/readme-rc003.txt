MoteDeck installed edition
====================================================

Scope: the install and uninstall steps below describe the upstream MoteDeck installer. The ButtonPoint private tree prevents generating an installer that would overwrite upstream; private runtime data uses %LOCALAPPDATA%\ClickPilot. For private-edition run, verification, and delivery entry points, see docs/guides/private-mouse-control.md in the source repository.

The installer is the primary distribution method for MoteDeck: it installs per user, automatically creates Start Menu and desktop shortcuts,
and registers a standard uninstall entry (Windows Settings → Apps → MoteDeck → Uninstall).

Current capabilities and usage steps follow the project home page and apps/windows/rc003/README.md; do not treat the historical
acceptance described in this file as proof that new source or an older public package includes every fix.

Status: this installer is a source/build candidate that has obtained partial Windows hardware verification and still needs a complete retest.
Selecting among multiple candidates, per-key recognition, ordinary mappings, valid voice PCM, visible recognized text, and
F5 leak prevention already have evidence from a real Xiaomi Bluetooth Remote 2 Pro. The current product only supports hold-to-talk on the physical microphone button; the latest
finish options, reconnection, sleep, and long-running use still cannot be treated as accepted. See "Hardware verification items" at the end of this file.

System requirements
--------
- Windows 10 1809 (internal version 17763) or later, 64-bit;
- The currently logged-on Windows account must belong to the Administrators group. Installation confirms UAC only once; typing
  another administrator account's password from a standard account cannot hand a pre-authorized task to the current standard account;
- Unsigned installer: the first time it runs, Windows SmartScreen may show "Windows protected your PC"
  ("Windows 已保护你的电脑"). This is expected behavior, not an error — this project has not purchased a code-signing certificate.

  Before you click "Run anyway" ("仍要运行"), first check that the SHA-256 of the installer (or the portable ZIP)
  matches the same file in the SHA256SUMS.txt produced by the same build. In PowerShell, for example (replace
  <文件名> with the filename you actually downloaded, such as
  MoteDeckSetup-0.8.6-unsigned.exe):

      Get-FileHash -Algorithm SHA256 .\<文件名>

  Compare the Hash value from the command output (case-insensitive) with the hash on the line for that same filename
  in SHA256SUMS.txt, character by character: continue installing only if they match; if even one character differs, do not
  run this file — download it again, or contact the publisher to verify the source. After the hashes match, click
  "More info" ("更多信息") in the SmartScreen prompt, then click "Run anyway".

Install
----
1. Run MoteDeckSetup-<版本号>-unsigned.exe;
2. The installer installs only into the current-user directory (%LOCALAPPDATA%\MoteDeck).
   The installer and the main program stay at ordinary privileges, do not set start with Windows, and do not install any drivers;
3. After the files are installed, one UAC prompt appears, used to write the independent administrator button component into
   Program Files and register an on-demand scheduled task with no logon trigger that only accepts fixed injection actions.
   After confirmation, everyday startup, starting the bridge, and Start with Windows no longer show UAC. If you cancel,
   all custom button mappings are disabled and only the original Windows button behavior remains; you can later retry by clicking "Repair permission" ("修复权限") on the "Button reception" ("按键接收") row of the "Device" ("设备") page;
4. The completion page checks opening the current new version by default. The program opens only the unified desktop settings window;
   when you need the remote service, click "Start bridge" ("启动桥接") on the "Device" page. Closing the window hides it to the notification
   area by default and keeps running; when you need to end it completely, change the "Device" page to "Exit completely" ("完全退出").
5. If an older portable edition in another folder is still running, the installer brings that old window to the front and stops the installation,
   so that an old edition is not still open after installation finishes. Choose "Exit completely" from the old edition's notification-area menu, then return to
   the installer and retry. The installer will not force-kill the old window, and it will not discard button changes that are unfinished or failed to auto-save.
6. Uninstall: Windows Settings → Apps → MoteDeck → Uninstall, or the uninstall entry in the Start Menu.
   Uninstall removes program files and shortcuts; personal data such as configuration, logs, and recordings remains in
   %LOCALAPPDATA%\RemoteMic\RC003. Delete that folder manually if you need a complete cleanup.

Fixed-version development
------------
ButtonPoint has removed application auto-update, official installer download, and rescue-install features.
Do not overwrite a private build with an official installer or official plugin package. The private Vokie plugin must be installed manually.

Pairing Xiaomi Bluetooth Remote 2 Pro
-------------------
1. Hold the remote's [Home] + [Menu] together until the remote enters pairing-advertising state;
2. Open Windows "Settings → Bluetooth & devices", wait for the remote to appear, and complete pairing;
3. This program finds already-paired devices automatically by Bluetooth name; you do not need to enter an address manually. If it finds 0
   or more than 1 matching device, the program refuses to guess and exits with an error, rather than connecting to one at random.

(Optional) Install VB-CABLE as a virtual microphone
------------------------------------
This program will not silently download, install, enable, or uninstall any virtual audio driver, and it will not change Windows
default input/output devices. If you want speech-recognition / dictation software to treat voice from the Xiaomi Bluetooth Remote 2 Pro
as a "microphone", you can explicitly click "Install virtual audio" ("安装虚拟音频") on the "Voice" ("语音") page, or
download and install official VB-CABLE yourself from the VB-Audio official website:

  https://vb-audio.com/Cable/

After installation, configure the direction manually as follows — the direction must not be reversed:

  - MoteDeck's "Output endpoint" (voice output device) setting  →  Prefer
    "CABLE Input — Windows WASAPI"; if that is absent, choose
    "CABLE Input — Windows DirectSound" (the virtual "speakers" side of VB-CABLE);
  - The microphone-input setting of the speech-recognition / dictation software          →  Choose "CABLE Output"
    (the virtual "microphone" side of VB-CABLE).

Do not choose Windows WDM-KS: the current PortAudio blocking playback API cannot open it. Newer versions
hide and reject that view, and also actually open the endpoint once before saving. If both sides are set to the same name,
or the direction is reversed, voice features will fail, but ordinary button mapping will still work.

Bundled install (optional): open the "Voice" page and click "Install virtual audio" on the "Virtual audio" row.
The program first explains that VB-CABLE by VB-Audio is independent Donationware and is not part of this project's GPL
code; the bundle ships only the Basic edition, not the paid A+B/C+D. Only after confirmation does it extract the official
VBCABLE_Driver_Pack45.zip already verified against a fixed SHA-256, and start the original VBCABLE_Setup_x64.exe through
Windows User Account Control (UAC). This program itself does not run as administrator.
UAC can be cancelled, and cancelling installs nothing. After installation, restart the computer, then return to
the "Voice" page and click "Apply" ("应用"); the program will select the detected CABLE Input. This entry only replaces
manual download and install with a bundled, offline, explicitly confirmed flow; you can still download and install manually from
https://vb-audio.com/Cable/.

The install directory also contains THIRD_PARTY_NOTICES.md, THIRD_PARTY_SOURCE.md,
ASSET_LICENSES.md, and the THIRD_PARTY_LICENSES folder, which document bundled components, corresponding
source, asset licenses, and complete licenses. They belong to the same release as the program itself and must not be deleted and then redistributed on their own.

First use
--------
1. Open "MoteDeck" or "MoteDeck Settings" from the Start Menu. The unified settings window has only
   the "Device" ("设备"), "Buttons" ("按键"), and "Voice" ("语音") pages:
     - The "Device" page shows Xiaomi Bluetooth Remote 2 Pro, button reception, the remote service, runtime logs, and desktop behavior;
     - The "Buttons" page sets single-click, double-click, long-press, and notes for the 13 physical buttons;
     - The "Voice" page sets virtual audio, the output endpoint, the voice program, the voice key, and a sound test.
   If UAC was cancelled during installation, "Button reception" shows "Administrator button component abnormal" ("管理员按键组件异常"); click
   "Repair permission" and confirm UAC to complete the install. You do not need to turn the whole of MoteDeck into an administrator program.
2. If you use VB-CABLE, on the "Voice" page confirm that "Output endpoint" ("输出端点") is CABLE Input. After installation
   you can click "Apply" on the "Virtual audio" row to select the detected endpoint automatically, or choose it manually from
   the drop-down; the program will not change Windows default input/output devices.
3. After editing mappings on the "Buttons" page, click "Done" ("完成") in the dialog and the program auto-saves; you no longer need a separate
   "Save mappings" ("保存映射") click. Restoring the built-in defaults also auto-saves immediately after confirmation. The physical microphone button can be set to "Hold to talk" ("按住说话"),
   or changed to an ordinary action; other buttons can only use ordinary actions. If auto-save fails, the bottom of the page shows
   "Retry save" ("重试保存"), and on-screen edits are not lost.
4. On the "Voice" page, choose the voice program and the voice key. Sogou, WeChat, and Doubao automatically read their current
   hold-style shortcuts, and all also keep an ordinary "Record" ("录入") button as a fallback. After a manual recording, the manual value is preferred, and it is overwritten only when
   you actively refresh and the read succeeds. Sogou and custom programs can be started by MoteDeck; UAC appears only when the user
   explicitly turns on administrator start. Cancelling or a failed start does not block the remote service.
5. Return to the "Device" page and click "Start bridge". This button uses only settings that have already been saved; it will not also save
   unapplied changes from other pages. The UI shows the real state: starting, waiting for Xiaomi Bluetooth Remote 2 Pro, connected, or
   start failed. After start, a MoteDeck icon appears in the Windows notification area; double-click restores
   the window, and right-click can open Settings or "Exit completely". Closing the window hides it to the notification area by default and keeps it running in the background;
   only after you actively change it to "Exit completely" will clicking close end the whole program.
   The application-update entry has been removed; "Export logs" ("导出日志") on the "Diagnostic logs" ("诊断日志") row lets you choose a save location and
   packs existing logs into a ZIP. If there are no logs, it says so accurately; existing logs can still be exported after diagnostic recording is turned off.
6. Use the arrow keys or OK to verify ordinary mappings. When the administrator button component is normal, the remote executes the saved
   custom mappings; when the component is abnormal, all custom button mappings are disabled and only the original Windows button behavior remains.
   Detection and automatic checks on the Buttons page can only prove that events were received; they cannot replace the result of an action in real software.
7. Before testing the microphone button, first open Notepad or any editable text box, place the caret in the input area, and manually press
   the shortcut currently configured for the voice program once, confirming that the voice UI appears and can enter text. The target voice program's
   microphone input should be set to CABLE Output. After the manual shortcut works, hold the remote
   microphone button and speak, then release and check whether text was entered. The program only performs hold-to-start and release-to-end; if the host software
   cannot finish normally from a physical keyboard, first adjust the host's own shortcut or voice mode.
   When WeChat is running, the program first activates the locally installed WeChat IME and sends the saved hold-style shortcut, then checks whether the system
   microphone is actually being used by WeChat; if it is still unconfirmed after one recovery retry, it releases the key and forbids opening the microphone further.

Stop / restart
-----------
- Closing the main window hides it to the notification area by default and keeps it running in the background; if you want clicking close to end the whole program, actively choose
  "Exit completely" on the "Device" page;
- Right-click the MoteDeck icon in the notification area and choose "Exit completely"; the program first stops the remote service normally,
  then cleans up BLE, HID, voice-hotkey, and audio resources. If stop fails, it restores the window and states this clearly,
  and will not pretend it has already exited;
- "Stop MoteDeck" in the Start Menu can be used as an external stop entry; open "MoteDeck" again and click
  "Start bridge" on the "Device" page to start again.

Uninstall
----
Uninstall from Windows "Settings → Apps", or from the "Uninstall MoteDeck"
entry in the Start Menu. The uninstall process first automatically stops a running bridge process, then deletes the program files
written at install time. Removing the administrator button component and the pinned scheduled task shows UAC once more; cancelling
that prompt aborts the uninstall, so that a task pointing at missing files is not left behind. Uninstall does not touch Bluetooth pairing records
on your system, and does not touch any virtual audio driver you installed yourself.

Uninstall does not automatically delete settings and logs: config.json, key_bindings.json,
logs\app.log, and logs\hid-helper.log remain under
%LOCALAPPDATA%\RemoteMic\RC003, because
the install script does not configure uninstall-deletion rules for these runtime-generated files. If this
computer will not install any RC003 edition again (installer or portable) and you do not need
to keep these settings and logs, you can manually delete the entire
%LOCALAPPDATA%\RemoteMic\RC003 folder after uninstall finishes; if you will still use
another RC003 install on the same computer, do not delete this shared directory.

Default button mappings
------------
  Microphone         Hold to talk; new configurations default to Right Alt, and end on release
  Power              Escape
  Up / Down / Left / Right   Corresponding arrow keys
  OK                 Enter
  Back               Backspace (Delete)
  Volume + / −       System volume + / −
  Home               Win+D
  Menu               Shift+F10
  TV                 Alt+Esc

Each of the rows above can be reassigned on the "Buttons" page of the settings window, and is auto-saved after you finish editing; only the physical microphone button
can be set to "Hold to talk". The microphone button can also be changed to an ordinary action.

Physical buttons and fixed behavior
------------------
- Xiaomi Bluetooth Remote 2 Pro has 13 physical buttons in total: 12 ordinary buttons (Power, Up/Down/Left/Right, OK,
  Back, Volume +/-, Home, Menu, TV) plus 1 microphone button;
- Only the physical microphone button can drive remote audio, and it can also be changed to an ordinary action. Toggle-style voice,
  older voice actions on other buttons, or secondary voice actions are disabled for the whole key after an upgrade and must be reselected and
  saved; the program will not automatically change an old configuration into hold-to-talk;
- Arrow, Backspace, and volume actions allow continuous execution on a long press; a custom key combination always performs one complete
  click and does not repeat on a long-press timer;
- Custom single-click, double-click, and long-press for buttons depend on the administrator button component; remote chords have been removed. When the component is abnormal,
  all custom button mappings are disabled and only the original Windows button behavior remains, so that original and custom actions are not
  executed at the same time;
- The remote has no independent physical mute key: "System mute" is only an optional action that can be assigned manually to another button,
  not the default mapping of any button;
- The "Back" key defaults to the Backspace action. If a Windows device delivered an unrecognized Raw Input
  signature, use the passive button capture/playback flow in the source package to learn the physical signature; do not guess
  scan codes directly, and do not write HID paths or Bluetooth addresses into settings.

What is not included
----------
- Does not include any input method or speech-recognition feature;
- Does not include a bridge program for T1, V60/PV60, or other devices;
- The installer will not silently install or configure any audio driver; a candidate may carry the official original VB-CABLE Basic archive from VB-Audio, verified against a fixed SHA-256,
  and starts the vendor installer only after the user explicitly
  confirms from the "Voice" page and accepts a separate UAC prompt;
- The target architecture is an ordinary-privilege main program plus an independent administrator button component; public builds still have ordinary-privilege exceptions.
  Temporary administrator start requirements follow the project home page; do not treat the target architecture as already-completed privilege acceptance;
- "Start with Windows" and "Start the bridge automatically when the program starts" are off by default, and take effect only after the user explicitly turns them on
  on the "Device" page. The two are not bound to each other.

Privacy and sources
----------
- This program does not persistently save or record real Bluetooth addresses, HID device interface paths/GUIDs, or device
  tokens;
- This candidate is a derived version continually maintained from the GPL-3.0-only upstream Windows implementation; file-level
  sources and local change records are in
  apps/windows/rc003/ATTRIBUTION.md in the project repository, and the project-wide adaptation statement is in
  COPYRIGHT and THIRD_PARTY_NOTICES.md at the repository root (copies of both files are also
  included in the install directory).

Hardware verification items
------------
Verified: selecting the only usable Xiaomi Bluetooth Remote 2 Pro among multiple candidates; recognition of all ordinary buttons on the mapping page; Notepad mapping;
non-zero ATVV PCM; visible recognized text produced by the host; and that the latest tests no longer insert native F5 date and time.

Still pending verification: first-install UAC; ordinary-privilege start with Windows after re-logon; one short press and continuous long press in four directions;
custom direction mappings; administrator button component repair / damage fallback; and, for the corresponding version, the three-page
settings flow, close-to-hide and exit completely, hold-to-talk with different voice programs, disconnect/reconnect, sleep recovery,
long-running use, latency, and security-software compatibility. Treat the actual experience of the current candidate as authoritative.
