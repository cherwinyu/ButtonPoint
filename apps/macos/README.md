# ButtonPoint macOS Client (Phase 0 Skeleton)

Cloud-first macOS desktop host built on top of the shared `motedeck` Python + Qt
core (`apps/windows/rc003/src/motedeck`) with platform-neutral mockable
contracts (`motedeck.platform_contracts`).

## Cloud-only development mode (no Apple Developer account)

- Runs on GitHub Actions Apple Silicon (`xcode-27`) via `.github/workflows/macos-ci.yml`.
- Phase 0–2 produce ad-hoc signed validation artifacts (`codesign --sign -`).
- Developer ID signing, `notarytool` notarization, and `.dmg` stapling remain
  opt-in behind CI secrets in Phase 3.

## Platform notes

- **Non-sandboxed distribution**: `CGEventPost` requires non-sandboxed execution
  and user-granted Accessibility / macOS 27.3 *System & App Protection Override*
  permission (`Privacy_Accessibility`).
- **Audio route**: Phase 1 MVP targets BlackHole virtual audio device for voice
  dictation routing.

## Local / CI verification

```bash
python3 apps/macos/runtime_check.py --json
python3 -m unittest discover -s apps/macos/tests -v
```
