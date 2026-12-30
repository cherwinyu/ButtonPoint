# Control Windows over Bluetooth with an Android phone

ButtonPoint keeps the phone receiver in Windows Settings. A paired Android phone can control the mouse, keyboard, and media in the current Windows foreground application. Computer-side reception is off on first use and can be enabled independently. Single-phone checks cover a paired phone and PC. Handoffs between multiple phones and PCs still need field testing.

## From pairing to first input

1. Pair Android and Windows in their system Bluetooth settings. Install the ButtonPoint Mobile debug build on a compatible phone. Allow Bluetooth connections when the application requests Nearby devices permission. Everyday control uses Bluetooth; USB and ADB are only for development acceptance testing.
2. In Windows, open **ButtonPoint → Settings → Phone Bluetooth → Manage** and select **Enable phone Bluetooth reception**. Wait for the Bluetooth-service-ready status, then select **Invite a system-Bluetooth-paired phone**. Invitations expire after 60 seconds.
3. Open **Devices** on the phone, add the paired computer and request control during the invitation. The first connection ends without control. In the PC management window, find the phone awaiting authorization, select **Authorize selected** and check that the Bluetooth address matches before confirming. If no row appears, start a fresh invitation and retry from the phone.
4. Request control of the authorized computer again. Once the header identifies it as the active computer, type `TEST` in an ordinary text editor on the computer and keep it focused. Tap **Enter** on the phone's home screen; the caret should move to line 2, column 1, with exactly one newline.

### If a control connection fails

| Phone notice | What to do |
|---|---|
| Turn on Bluetooth in Quick Settings. | Open Quick Settings or Control Center on the phone. If the Bluetooth tile says **Connection restricted**, tap it to allow connections, then retry in ButtonPoint. On some phones the switch in Settings can stay on while connections are restricted. Keep the existing pairing. |
| Approve or resume on the PC. Retry. | Check the phone on the PC. Approve a new phone during an invitation or resume a paused phone, then reconnect. The notice alone does not confirm a pending request. |
| Disconnect another phone and retry. | The receiver has reached its connection limit. Disconnect an unused phone from this PC. |
| Update both apps, then reconnect. | The apps use incompatible control versions. Update ButtonPoint on both the PC and the phone. |
| Check the PC receiver and retry. | Check Bluetooth and the receiver. A timeout or an incomplete reply can leave the phone without a specific reason. |

## Everyday operations

In a short landscape window, the connection status, page tabs and voice controls sit on the left. The selected page opens on the right. On the D-pad page, scroll down for the app switcher, Esc and Backspace if the shortcuts do not all fit. At large text sizes the app switcher and Backspace can appear as icons with spoken labels.

| Operation | Expected behavior |
|---|---|
| Home-screen Up/Down/Left/Right | Each tap sends one keyboard arrow key. Moves the text caret inside a text box. |
| Home-screen center pointing stick | Push in any direction starting from the red dot; the farther you push, the faster the pointer moves. Hold the offset for continuous movement, and return to the start or release to stop. Tapping the red dot does not click the mouse. |
| Touchpad and mouse buttons | Slide with one finger on the second page to move the pointer. Both of the first two pages have Left Click, Right Click, and a dedicated Enter button. Middle click and other actions are in the Key Library. |
| Two-finger scrolling | Supports all four directions. The pointer remains stationary during finger-lift cleanup; pointer movement resumes when the remaining finger continues moving. |
| Keyboard and media | Arrows, Enter and its combinations, Backspace, Esc, Tab, context menu, copy/paste, paging, minimize window, show desktop, volume, and media playback act on the current computer. |
| Switch applications | Opens Windows' built-in Task View; the Task View icon on the primary taskbar may stay hidden. Tap Esc to return to the original window, or left-click the target window using the touchpad. |
| Switch phone apps | A connected session stays active. The connection notification names the target computer and lets you return or disconnect. Leaving the remote ends the current pointing, dragging, and recording gestures. |
| Stop and disconnect | Windows can pause new control requests, end its current v2 controller, or stop phone reception. In the phone’s connection notification, use **Disconnect** to stop the service. If the action is hidden, expand the notification. Some phones show actions when you press and hold the notification. Request control again after restoring reception. |
| Change button scheme | On the Devices page, open the current computer's button scheme / restore defaults, then edit and save while connected. The computer stores mappings for this phone; arrows and pointer directions retain their original behavior. |
| Hold to talk | Focus an ordinary text box on the computer where text should be written. Press and hold the voice area on any phone page; on first use, allow microphone permission and then press and hold again. Speak once the recording timer appears. Release, wait for wrap-up, and check the text on the computer; tap Cancel during wrap-up to stop remaining audio. |
| Send | **Send** on all four pages presses Enter once by default. Enable **Send with Ctrl+Enter** on the Devices page to switch to the chord; **Enter** on the first two pages always sends plain Enter. **Send** is temporarily disabled during recording and wrap-up. The Simplified Chinese resources use 发送, 发送使用 Ctrl+Enter, and 回车. |
| Interface language | Open **App language** at the top of **Devices** and choose Use system language, Simplified Chinese, or English. On Android 13 and later, you can also use the system app-language setting. |
| Button feedback | Enable vibration and key sounds independently on the Devices page. Both sliders have five levels. Vibration previews each level as you drag. The sound preview plays on release. Tap Try it to preview both locally. Vibration defaults to level 3 and follows system haptics. Key sounds default to off, with level 5 selected. Their volume follows the phone ringtone. The slider adjusts ButtonPoint alone. Silent mode, vibrate mode, and zero ringtone volume suppress sound. Recording can start with one vibration. Continuous pointer movement and scrolling stay quiet. |

## Experimental multi-device control

On Windows, select an online supported phone in the receiver window and choose **Request control from the selected phone**. An idle phone can accept automatically. A phone already controlling another computer prompts on screen or in the connection notification. The control protocol keeps the current controller until a valid approval. Foreground confirmation behavior is tracked separately from protocol tests. The original input is revoked before a new controller becomes active.

**Pause new control requests** keeps the current controller and survives a receiver restart. **End current phone control** closes the active v2 input gate, then waits for cleanup. **Emergency stop** stops phone reception. Pairing, authorization, online connection and active control appear separately.

External WeType output completion is still unverified. When the active recording cannot be proven settled, the receiver keeps the handoff blocked until it can establish that the old output has ended.

## Disconnection and recovery

- The Devices page can save up to eight computers. A/B/C bookmarks from older versions are imported into the list. The header shows the computer receiving input. Opening another computer's settings keeps the current controller active.
- If the phone reports that the computer has not permitted the connection, check authorization in the computer's management page. **Pause** and **Revoke** immediately disconnect that phone. After **Resume**, reconnect manually. After **Revoke**, repeat invitation, verification and approval before reconnecting.
- If the phone reports that the window list could not be opened, release the Win and Tab keys on the computer keyboard and retry on a normal unlocked Windows desktop. If it still cannot open, switch windows manually on the computer.
- Windows receivers from 0.5.4 through 0.5.10 used the taskbar button. When paired with an older APK, the phone may show the older prompt to check taskbar settings or error code `task_view_unavailable`.
- If the phone reports a connection failure, confirm Bluetooth is on at both ends and the target is still in the system paired list, then check whether Windows reception is enabled and the service is ready. Turning off computer reception and link drops can both show `read_or_connect_failed`.
- Deleting a computer from the phone removes only the local bookmark. To revoke access, revoke authorization on the computer. If the computer is locked, unlock it locally before operating.
- If the phone reports that the computer cannot take dictation and asks you to check phone reception and voice input settings (English resource `voice_unavailable`: "Check the phone receiver and voice input settings on the computer."), confirm on the computer that WeType is running, ButtonPoint's active voice scheme uses the remote microphone, and the hold key matches WeType's setting. Check VB-CABLE, re-enable phone reception, and reconnect from the phone. When upgrading, restart ButtonPoint's physical-remote bridge process as well.

## Acceptance and scope

Phone dictation uses the computer's currently configured WeType hold-to-talk shortcut and VB-CABLE. Dictation wrap-up can take close to the length of the utterance. If computer focus changes, the IME is already busy, or the audio route is unavailable, the phone displays the reason. The Windows receiver continues to keep mouse drag-lock disabled. Cross-computer switching, coexistence with physical RC003, and per-version live-device records are in [Windows acceptance records](../../apps/windows/rc003/TESTING.md).

The Android test package independently uses package name `com.clickpilot.mobile.debug` and its own version number. Developers can see the [Android build guide](../../mobile-controller/android/README.md) and [wire protocol](../../mobile-controller/docs/protocol.md).
