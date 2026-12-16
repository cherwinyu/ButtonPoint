ButtonPoint portable edition - Xiaomi Bluetooth Remote 2 Pro Windows client
================================================

This is a portable edition that runs after extraction, not an installer. First extract the entire ZIP completely, then double-click the single
"ButtonPoint <version>.exe" at the root of the extracted directory. The other two folders at the root are "app" and
"docs"; do not copy the EXE alone, and do not move, rename, or delete components inside "app".
"docs" holds only usage notes, licenses, and source materials; it is not involved in running the program.

Switching from an older version
--------
If another directory or an older version of this application is already running in the same Windows logon session, the current version will explicitly
ask whether to switch. After you choose "Yes" ("是"):

- An older version that supports a normal exit request will handle unsaved prompts and exit on its own; if the user cancels the exit, the current
  version stops the switch and will not keep waiting falsely;
- If an even earlier older version does not accept the exit request within 5 seconds, the current version immediately prompts you to right-click ButtonPoint in the notification area at the lower right and choose "Exit completely" ("完全退出");
- After the older version has fully exited, the current version from this double-click continues opening automatically.

The program will not force the older version to end, and it will not discard unsaved button changes. When an earlier version cannot return a cancel result,
the current version stops after a bounded wait and will not sit unresponsive. If the user cancels, the older version does not exit,
the exit state cannot be confirmed, or the switch request cannot be cleaned up safely, the current version will not start. The window title shows
the current version number, which can be used to confirm which edition finally opened.

Basic use
--------
1. The first time you use this edition, first click "Select device" ("选择设备") on the "Device" ("设备") page, add a Xiaomi
   remote already paired in Windows, then click "Use this device" ("使用此设备"). The software only receives this one remote that has been added and is currently selected. Previous button mappings
   and voice settings are kept. Then, on the "Voice" ("语音") page, choose the output endpoint, voice program, and voice key.
2. On the "Device" page, click "Start service" ("启动服务"), or turn on automatic start of the remote service after the program starts, if you need that.
3. Closing the window hides it to the notification area by default, and the remote service keeps running. If you want closing the window to end the whole
   program, change the "Device" page to "Exit completely" ("完全退出").
4. To exit completely, you can also right-click the ButtonPoint icon in the notification area and choose "Exit completely".

Fixed-version development
------------
ButtonPoint has removed application auto-update, official installer download, and rescue-install features.
Do not overwrite a private build with an official installer or official plugin package. The private Vokie plugin must be installed manually.

Permissions and start with Windows
------------
Open the main program by double-clicking it directly. The program chooses the button path according to the actual privileges of the current process: when administrator privileges are already present it
opens directly, including cases where UAC is turned off or the system defaults to running as administrator, and it no longer requires installing an administrator button component that the current run
does not need. Under ordinary privileges, component operations that need administrator rights request Windows UAC separately.
Successful component enablement does not mean a real remote and every privilege scenario have already passed.

Under ordinary privileges, when the Xiaomi remote's administrator button component is not enabled, the program shows "Recommended: turn on administrator button permission" ("建议打开管理员按键权限"): the highlighted button
is "Turn on" ("打开"), and next to it is the text button "Don't turn on" ("不打开"). Choosing "Turn on" shows one Windows UAC prompt; after a successful confirmation,
the main program, later ordinary startups, and Start with Windows all stay at ordinary privileges and do not show UAC repeatedly. If you choose "Don't turn on"
or authorization fails,
all custom button mappings are disabled and only the original Windows button behavior remains. You can retry by clicking "Enable remapping" ("启用改键") on the "Button reception" ("按键接收")
row of the "Device" page. The currently logged-on account itself must belong to the Administrators group; you cannot temporarily
type another administrator account from a standard account as a substitute. Start with Windows can be turned on from the "Device" page, but moving or deleting the extracted
directory will make that startup entry invalid.

Data and removal
----------
Settings and logs for a ButtonPoint private portable candidate live under %LOCALAPPDATA%\ClickPilot. Other copies that run the same private configuration use that configuration root. Older upstream MoteDeck packages may use %LOCALAPPDATA%\RemoteMic\RC003, which is official data.
If you will no longer use ButtonPoint with the same private configuration, click "Remove permission" ("移除权限") on the "Device" page and confirm UAC.
That revokes permission for this private button helper; copies that use the same private helper will need to be authorized again. After exiting the program you can remove
the extracted directory. Removing the extracted directory does not clean up the helper, settings, or logs. Keep any ButtonPoint configuration you still need,
and also keep the independent data directory of upstream MoteDeck.

This test build still needs retesting with a real Xiaomi Bluetooth Remote 2 Pro, a real input method, and long-running use. Licenses, third-party sources, and
asset notes are in LICENSE.txt, COPYRIGHT.txt, THIRD_PARTY_NOTICES.md,
THIRD_PARTY_SOURCE.md, ASSET_LICENSES.md, ATTRIBUTION.md, and the
THIRD_PARTY_LICENSES directory under this "docs" directory.
