# ButtonPoint macOS Client

Cloud-first macOS desktop host built on top of the shared `motedeck` Python + Qt
core (`apps/windows/rc003/src/motedeck`) with platform-neutral mockable
contracts (`motedeck.platform_contracts`).

## Cloud-only development mode (no Apple Developer account)

- Runs on GitHub Actions Apple Silicon (`xcode-27`) via `.github/workflows/macos-ci.yml`.
- Phase 0–2 produce ad-hoc signed validation artifacts (`codesign --sign -`).
- Developer ID signing, `notarytool` notarization, and `.dmg` stapling remain
  opt-in behind CI secrets (`APPLE_SIGNING_IDENTITY` / `APPLE_NOTARY_PROFILE`) in Phase 3.

## Platform notes

- **Non-sandboxed distribution**: `CGEventPost` requires non-sandboxed execution
  and user-granted Accessibility / macOS 27.3 *System & App Protection Override*
  permission (`Privacy_Accessibility`).
- **Audio route**: Phase 1 MVP targets BlackHole virtual audio device for voice
  dictation routing (`streaming_v2` 16 kHz mono PCM16 LE).

## Phase 3 cloud packaging & CI coverage (verified on `43dce7a`)

- **Menubar 4-state monochrome icons**: `apps/macos/build/package_macos_adhoc.py`
  packages all four `skin-spec/apple-assets/menubar/buttonpoint-menubar-{idle,active,attention,stopped}.svg`
  assets into `ButtonPoint.app/Contents/Resources/menubar/` (verified byte-for-byte
  in `apps/macos/tests/test_macos_phase1_host_and_packaging.py`).
- **Dual `Info.plist` permission templates**: both `apps/macos/Info.plist.template`
  (`CFBundleExecutable=ButtonPoint`, `CFBundleVersion`, `_buttonpoint._tcp`,
  Bluetooth/LocalNetwork/Microphone usage descriptions) and
  `mobile-controller/ios/Info.plist.template` (`_buttonpoint._tcp`,
  LocalNetwork/Camera/Microphone usage descriptions) are linted with `plutil -lint`
  in `macos-ci.yml` / `ios-ci.yml` and asserted in unit tests.
- **DMG installer layout**: `stage_dmg_folder()` embeds `ButtonPoint.app`,
  `/Applications` symlink, `.background/dmg-background@2x.png`, and
  `.background/dmg-layout-v1.json`, verified by `hdiutil verify`.
- **Cloud snapshot gates**: `MAC-SNAP-01..05` (14/14), `IOS-SNAP-01..05` (34/34),
  and `IOS-P2-01..14` (26/26) run unconditionally in Apple Silicon CI.

## Local / CI verification

```bash
python3 apps/macos/runtime_check.py --json
PYTHONPATH=apps/windows/rc003/src:apps/macos/src python3 -m unittest discover -s apps/macos/tests -v
```
