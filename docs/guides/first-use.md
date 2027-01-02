# First use of ButtonPoint

ButtonPoint currently runs from source (there is no public binary release yet). Open ButtonPoint Settings using the [Windows source-run guide](run-from-source.md), or see the [ButtonPoint documentation index](../README.md) for architecture and setup guides.

1. After pairing in Windows, [select the remote](../../apps/windows/rc003/README.md#2-select-a-device-in-buttonpoint) on ButtonPoint's Devices page. Once connected, press a direction button to confirm input.
2. On the Buttons page, [configure actions](../../apps/windows/rc003/README.md#3-configure-buttons) for single presses, double presses, or long presses. When using Mousemaster, see [actual D-pad actions](private-mouse-control.md#actual-d-pad-actions).
3. On the Voice page, [configure voice input](../../apps/windows/rc003/README.md#4-configure-voice). When using VB-CABLE, select `CABLE Input` for application output and `CABLE Output` for the input method's microphone. Vokie users can also configure a direct connection using the [private plugin instructions](../../plugins/MoteDeck2Vokie/PRIVATE-INTEGRATION.md).

## Troubleshooting

- If paired but disconnected, or if a GATT query fails, see [Bluetooth connection troubleshooting](private-mouse-control.md#bluetooth-connection-troubleshooting).
- For button mappings, voice hotkeys, or an input method receiving no sound, see the [RC003 FAQ](../../apps/windows/rc003/README.md#faq).
- If playback becomes muted when WeType starts voice input, see [restore playback during voice input](playback-unmute-on-voice.md).

### WeType capture route unavailable (`voice_route_unavailable` / `wetype_ime_inactive`)

On WeType `3.0.4+`, `wetype_update.exe` owns the Windows WASAPI capture session and starts only after WeType's TSF profile is activated in a text field. If another input method is currently active, background processes such as `wetype_server.exe` and `wetype_service.exe` have no capture session, so Windows `AudioPolicyConfig` rejects per-app capture routing (`HRESULT 0x80070057`) and ButtonPoint fails closed with `voice_route_unavailable` (logged as `wetype_ime_inactive`).

1. Focus the target text field and switch the active Windows input method to **WeChat IME (WeType)** (for example with `Win + Space`).
2. Confirm that WeType is active in that field (which spawns `wetype_update.exe`), then retry voice input.

### WeType becomes slow after running for a while

If typing starts slowly or voice activation is noticeably delayed, compare the following in the same text field while the slowdown is still present.

1. Type a few characters with the physical keyboard, then use `Win + Space` to switch from WeType to Microsoft Pinyin and back to WeType. Retry after each switch. If switching back also restores responsiveness, switching can provide temporary recovery. If only WeType is slow, continue typing with Microsoft Pinyin for now.
2. If both input methods are slow in the original application, retry in local Notepad. If voice activation is slow, trigger WeType's voice shortcut with the physical keyboard; Windows dictation with `Win + H` can also serve as a comparison. If only remote activation is slow, see [voice-hotkey troubleshooting](../../apps/windows/rc003/README.md#the-remotes-voice-button-does-not-activate-the-input-method).
3. On recurrence, record the application, input-method version, whether the delay occurs before input starts or while waiting for the text-organization status after speaking, and whether it recurs after switching back. Record elapsed times and observations; no additional content is needed.
