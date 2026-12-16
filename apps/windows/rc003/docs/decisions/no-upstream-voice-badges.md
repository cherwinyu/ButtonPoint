# Decision: do not take official MoteDeck voice-slot tray badges

ButtonPoint's built-in appearance uses the brand icon on the window, ordinary
tray, and taskbar. The optional skin artwork
can change the running window and taskbar appearance independently of voice
mode. Official MoteDeck's voice-slot tray badge system is fully removed.

## What was removed

- The `voice_tray_badge_enabled` setting, including the upstream default of on.
- Generation and caching of `voice-tray-badge-*.png`.
- Tray icon replacement from those PNGs, including on slot change, reconnect,
  and startup.
- The settings switch "托盘指示当前模式" ("Show current mode on the tray") and the per-key badge editor
  (`VoiceKeyBadgeDialog`).

An old config that still has `voice_tray_badge_enabled=true` cannot activate
badges. The first load writes a sidecar backup `retired-voice-tray-badge.json`
next to the settings file and drops the field from the runtime view. The next
save does not write the deprecated field. Voice slots, hotkeys, audio, and
other settings are left unchanged. Leftover slot `badge_*` fields are kept so
existing voice-mode toast colors are not reset; they no longer drive the tray.

## What stays

- ButtonPoint brand / `brand_icon_mode` defaults, tray artwork, and taskbar identity.
- Voice slots themselves (name, hotkey, input source, enable/disable).
- Voice-mode switch toasts. That is a separate bubble, not the tray badge.

## Upgrade exclusion

When ingesting official MoteDeck changes, treat the following as excluded.
Do not restore them through defaults, UI, or tray icon selection.

1. `voice_tray_badge_enabled` or any new default that turns slot badges on.
2. Rendering or selecting `voice-tray-badge-*.png` as the tray icon.
3. `VoiceKeyBadgeDialog`, `voiceTrayBadgeSwitch`, or equivalent editors.
4. Runtime hooks that redraw a slot glyph over the brand tray icon.

## Review checklist

- [ ] Diff does not add `voice_tray_badge_enabled` to `default_config()`.
- [ ] Tray source stays on `resources.find_tray_icon` / brand assets.
- [ ] No new `voice-tray-badge-*.png` writer is wired from settings or the bridge.
- [ ] Voice-page QML has no badge switch, badge button, or badge dialog.
- [ ] Isolated tests still assert: old `enabled=true` does not activate; a new
      config never writes the key; slot change, reconnect, and startup do not
      create badge PNGs; leftover PNGs are not used; voice slots and toasts
      remain.
- [ ] Native Win32 toasts and the interactive desktop are not used for this QA.

The behavioral gates live in `tests/test_voice_tray_badge_removal.py` and the
policy module `motedeck/voice_tray_badge.py`.
