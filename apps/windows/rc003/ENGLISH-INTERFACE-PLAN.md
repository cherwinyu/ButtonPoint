# ButtonPoint UI copy and English-support work plan

## Goals and acceptance scope

Implement the eight renames on the UI-ambiguity list. The Windows client offers Simplified Chinese and English. The entry is **Settings → General → Interface language** (current Chinese UI: 「设置 → 常用 → 界面语言」). Existing installations keep Chinese by default. After a language switch, the current interface refreshes immediately, and the last choice is restored on the next launch.

The English scope covers the five main pages, the configuration wizard, the tray, confirmation dialogs, shortcut recording, in-app diagnostic feedback, and accessibility names. Language selection affects display only. Physical key mappings, recorded shortcuts, voice profiles, import/export formats, and plug-in IDs continue to use their existing definitions. Names reported by devices, account names, paths, user-defined labels, Windows system dialogs, and third-party software UI are shown as they come from their own sources. English speech recognition uses a third-party input method or Vokie's own language settings.

## Implementation plan

| Stage | Work | Completion criteria |
|---|---|---|
| 1. Confirm copy | Check the eight names, the actual behavior each button triggers, and the prompt text. Fix the translations of VB-CABLE, CABLE Input, CABLE Output, Mousemaster, Vokie, and WeType | In both Chinese and English, the name makes the target and the scope of impact clear |
| 2. Language foundation | Add language selection and persist the local preference. Use the Qt translation mechanism to update the window and already-open pages, and ship the English strings with the client | Bidirectional switching works in the same run, the choice is kept after restart, and it works offline |
| 3. Complete the translations | Cover pages, tooltips, dialogs, status prompts, and accessible names. Proof placeholders and technical terms, and keep user input and original device names | Menus, diagnostics, and edit operations can be completed in English, and missing product strings can be found by a check |
| 4. Bilingual verification | Walk through the device, buttons, voice, pointer, and settings pages in both Chinese and English. Check the minimum window, long labels, light/dark themes, shortcuts, and status updates | No critical text is truncated, and existing physical-key wiring, save, and confirmation operations still work |
| 5. Delivery | Record the automated checks actually run, the actual Windows UI, and anything that still needs a physical remote or audio acceptance. Update the version, deploy, and merge as authorized | The submitted and verified versions match, and the previous version can be restored at deploy time |

## Required test flows

- Switch to English in Settings, then switch back to Simplified Chinese. Reopen the program and verify the last language choice.
- In both languages, confirm remote connection, button reception, and Mousemaster status. Inspect single-click, double-click, and long-press mappings on the D-pad, and the physical-key wiring.
- Open the voice-app configuration wizard, the VB-CABLE test prompt, WeChat talk-key sync, and the Vokie install instructions. Check that help tips match the real actions.
- Open the reset confirmation on the Buttons page and check that it names the current layout. Record bindings and voice preferences before and after a language switch, and check the saved data.
- At 1080×660, inspect focus, long copy, buttons, and dialogs in both the light and dark interfaces. Automated checks run in an isolated configuration. Physical remotes, audio, and third-party hosts are recorded separately according to actual acceptance.

## Maintenance

When adding new copy, also add the English string. Pass numbers and names into translation templates as parameters. Visible-state decisions use stable status codes or raw values; do not decide behavior from translated text. Verify each batch of changes with string-coverage checks, placeholder checks, and regression checks that preserve user data.

## Verification results for this round

0.4.7 completed the eight copy adjustments, and the English strings are loaded locally with the interface. Automated regression covers instant Chinese/English switching, language persistence after restart, the five main pages, button-mapping data, and the English save-failure prompt.

The full Windows test run had 4,462 items, of which 4,453 passed and 9 were skipped for environmental conditions. Window acceptance used an isolated configuration and checked the Chinese and English interfaces at 1080×660, light and dark themes, button wiring, reset confirmation, and the Vokie entry in Advanced settings. Retests covered the fixes for truncated English button and voice descriptions, and for the double-click-interval control going out of range. Physical remotes, the audio loop, and live connections to third-party software remain pending device acceptance.

## English summary

The Windows app offers Simplified Chinese and English under **Settings → General → Interface language**. Language changes apply to the interface and accessibility labels and are saved locally. Key mappings, voice presets and plug-in identities use their existing formats. Windows dialogs and third-party apps follow their own language settings. Acceptance covers both languages, minimum-size layouts, both themes, and the connection, mapping and voice setup flows.
