# Decision: Do not rely on screen icons for app switching

Confirmed 2026-11-24. Applies to every entry point through which ButtonPoint triggers "Switch applications" on Windows, including the phone, the physical remote, and button remapping.

**Opening the window list by clicking or activating a desktop, taskbar, or other screen icon is prohibited.** Coordinate clicks, image-recognition clicks, and calling `Toggle` or `Invoke` on the taskbar `TaskViewButton` via UI Automation are all covered by this restriction, including fallback paths. Asking the user to show the icon, or having the program temporarily show the icon and then restore it, is also not an acceptable solution. Once the window list is open, the user actively clicking a target window is a normal selection operation.

## Existing implementation and replacement requirements

0.5.4 introduced the taskbar control path, and 0.5.5 added a prompt when the control cannot be found. 0.5.11 changed the phone receiver to send Win+Tab in stages: establish physical-key tracking on the normal interactive desktop, briefly observe the system foreground after press, and then release the keys for that operation under protection. The user requires Windows' built-in Task View; acceptance must identify Task View's virtual-desktop bar from a real input entry point while the icon remains hidden throughout, and verify cancelling back to the original window, selecting into the target window, and the key state both inside the list and after exiting. Legacy window switchers and custom app-drawn lists do not satisfy this acceptance criterion.


## Physical remote validation

Open Task View with the physical remote while its taskbar icon is hidden. Observe Ctrl, Alt, Win and Tab before opening, while the list is visible, and after both cancellation and target selection. Repeat with the phone control. Check keys held by the user separately from keys owned by ButtonPoint.
