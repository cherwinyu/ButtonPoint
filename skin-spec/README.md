# ButtonPoint skin resources

Windows Settings and Android Devices can save their platform's official template from **Appearance and skins**. Save or download a template, extract it, replace a PNG in the same path and size, and create a ZIP. The bilingual [author and user guide](author-guide.txt) covers importing, updating, rollback, and asset authoring.

可在 Windows 设置或 Android 设备页的“外观与皮肤”保存对应官方模板。解压后替换同名、同尺寸的 PNG，压缩成 ZIP 再导入。可查看[中英文制作与使用说明](author-guide.txt)。

The [registry](../apps/windows/rc003/src/motedeck/assets/skin-spec/registry-v1.json) is the canonical v1 contract. Both packages export their offline template from `bundled/`. The unedited template keeps built-in rendering via transparent canvases and program fallbacks. Optional color cards start in `guides/optional-palettes/`. The approved RC003 photo starter is also a guide, so importing the ZIP leaves the application's photo geometry untouched. Juniper supplies an independent designed style. The fixture directory is the fixed v1 compatibility corpus. Each `index.json` row identifies the expected result on both platforms.

## Reproduce the ZIPs

The design workflow explains how to record references and rerun affected visual states. Run the builder with Python 3.12 and Pillow from the checkout.

```powershell
python skin-spec/skin-builder.py init .build/my-skin --platform dual --theme both --variant basic --name "My Skin"
python skin-spec/skin-builder.py validate .build/my-skin
python skin-spec/skin-builder.py build .build/my-skin .build/my-skin.zip
python skin-spec/skin-builder.py inspect .build/my-skin.zip
python skin-spec/skin-builder.py preview .build/my-skin.zip .build/my-preview --platform windows --theme light
python skin-spec/skin-builder.py diff .build/previous.zip .build/my-skin.zip
```

Use `--variant complete` for all slot canvases or `--example juniper` as a starting point. Windows preview uses PySide6. Android preview uses the existing Gradle and Robolectric environment. Each renderer uses a separate profile for the preview. Select a single platform when checking a package with an unsupported contract on its other platform. The other platform is reported as discovered and unvalidated in that check.

On Windows, open **Settings → Appearance and skins**. **Import** opens a light and dark preview before the confirmation. Use **Preview** by the skin selector to view a built-in or installed skin. In the authoring dialog, select an extracted template to inspect the file list, preview the artwork, or build a new ZIP. To update package information or Windows title settings, choose an existing ZIP, select the fields to replace, and use **Save edited ZIP**. Leave a selected field empty to clear its value. Save to a new filename, then import the ZIP and choose the installed skin to update.

On Android, expand **Appearance and skins**. Use **Preview skin** on a pending import, or **Manage → Preview skin** on an installed skin. Switch **Light** and **Dark** to inspect each theme and its fallback counts. Close the preview to return to the existing import or management controls.

Run from the repository root with the pinned Windows development interpreter and Pillow.

```powershell
$python = "apps/windows/rc003/.venv/Scripts/python.exe"
& $python skin-spec/generate.py --out .build/skin-resources --verify
```

Use `--bundled` only when intentionally refreshing the build inputs. The separate `--fixtures` option writes a new corpus to an empty directory. Preserve shipped contract fixtures when developing future versions. The generator also writes the Juniper example and a SHA-256 list. The runtime templates contain page location diagrams, an example atlas, palette guide, nine-slice diagram, remote hotspot drawings, Android direction-ring guide, and a complete per-slot TSV in `guides/`. The TSV includes each slot's drawing component and on-screen location from the [coverage index](coverage-v1.tsv).

## Automated checks

- Windows runs `tests.test_skin_archive`, `tests.test_skin_runtime`, `tests.test_skin_visual`, and `tests.test_skin_app_appearance` alongside the normal RC003 suite.
- Android uses the standard `testDebugUnitTest`, `lintDebug`, and build tasks. Tests in the `skin` package include the shared archive corpus and render and input checks.
- `windows-probe.py` runs the real QML renderer in an isolated offscreen configuration with mocked services. Pass `--repo`, `--out`, optional `--screens`, and an optional `--skin`. Use `--duration 1800` for the synthetic stability exercise. Hardware input, real DPI monitors and live voice acceptance require separate sessions.

## Apple profiles (`macos` & `ios`) and cloud UI snapshots

The canonical Apple profile registry lives in [apple-profiles-v1.json](apple-profiles-v1.json), paired with the full UX specification in [apple-clients-ux-spec.md](../docs/development/apple-clients-ux-spec.md):

- `macos` inherits the 89-slot `windows` v1 contract and adds macOS menu bar monochrome template icon, `.icns` app icon, traffic-light safe margin (`78pt`), and `⌘/⌥/⌃` shortcut glyph rules.
- `ios` inherits the 67-slot `android` v1 contract and adds Home Indicator safe-area clearance (`≥ 110pt` touchpad bottom clearance), edge-gesture protection (`20pt`), Haptics tiers, and Local Network fallback requirements.

Validate and inspect existing `.clickpilotskin` archives against the Apple profiles, or verify the cloud preview plan in Phase 0 with `--dry-run`:

```bash
PYTHONPATH=apps/windows/rc003/src python3 skin-spec/skin-builder.py validate skin-spec/bundled/ButtonPoint-Skin-Template-Windows.zip --platform macos
PYTHONPATH=apps/windows/rc003/src python3 skin-spec/skin-builder.py validate skin-spec/bundled/ButtonPoint-Skin-Template-Android.zip --platform ios
PYTHONPATH=apps/windows/rc003/src python3 skin-spec/skin-builder.py preview skin-spec/bundled/ButtonPoint-Skin-Template-Windows.zip .build/mac-preview --platform macos --theme dark --dry-run
PYTHONPATH=apps/windows/rc003/src python3 skin-spec/skin-builder.py preview skin-spec/bundled/ButtonPoint-Skin-Template-Android.zip .build/ios-preview --platform ios --theme light --dry-run
```

Run the Apple profile test suite in cloud CI (Linux or macOS):

```bash
PYTHONPATH=apps/windows/rc003/src python3 -m unittest discover -s skin-spec/tests -v
```

### Phase 1 Apple layout tokens & executable snapshot acceptance

- Machine-readable layout tokens: [apple-layout-tokens-v1.json](apple-layout-tokens-v1.json)
- Executable snapshot acceptance matrix (`MAC-SNAP-01..05` & `IOS-SNAP-01..05`): [apple-snapshot-acceptance-v1.json](apple-snapshot-acceptance-v1.json)
- Cloud CI verifier CLI:

```bash
python3 skin-spec/verify_apple_snapshots.py --list --platform all
python3 skin-spec/verify_apple_snapshots.py --check-dir artifacts/snapshots/macos --platform macos
python3 skin-spec/verify_apple_snapshots.py --check-dir artifacts/snapshots/ios --platform ios
```

### Phase 2 iOS SwiftUI skin export, AppIcon & accessibility spec

- SwiftUI implementation spec (AppIcon, VoiceOver, Dynamic Type AX1–AX5, 3-path pairing state machine): [ios-swiftui-implementation-spec.md](../docs/development/ios-swiftui-implementation-spec.md)
- Machine-readable AppIcon & accessibility spec: [ios-appicon-and-a11y-spec-v1.json](ios-appicon-and-a11y-spec-v1.json)
- Export a SwiftUI-ready iOS skin bundle (`ios-skin-bundle.json` + `assets/{light,dark}/...`):

```bash
PYTHONPATH=apps/windows/rc003/src python3 skin-spec/skin-builder.py export-ios skin-spec/bundled/ButtonPoint-Skin-Template-Android.zip .build/ios-default --skin-id default
```
