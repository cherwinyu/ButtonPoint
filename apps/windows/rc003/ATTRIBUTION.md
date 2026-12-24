# Windows edition attribution and change notes

## Repository history

The historical origin of this repository is [`HD838A/remote-mic-app`](https://github.com/HD838A/remote-mic-app).
The current ButtonPoint Windows edition is maintained independently in this repository ([`cherwinyu/ButtonPoint`](https://github.com/cherwinyu/ButtonPoint)), derived from [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck); the macOS/Swift project is outside this repository's maintenance scope.
This page records the history of the code and the repository. For specific third-party code and licenses, see the text below and
[`THIRD_PARTY_NOTICES.md`](../../../THIRD_PARTY_NOTICES.md) at the repository root.

The Windows RC003 client in this directory is adapted from the following GPL-3.0-only projects:

- Upstream project: [`nijez/open-voice-bridge`](https://github.com/nijez/open-voice-bridge)
- Upstream Windows implementation: `apps/windows/rc003/`, historical repository
  [`ZSTDJan/windows-remote-mic-app`](https://github.com/ZSTDJan/windows-remote-mic-app)
- Upstream MoteDeck repository: [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) (baseline: MoteDeck 0.2.3, with applicable fixes reviewed up to v0.2.8 / upstream `main` `2d45d5c52637a91ecc502cd3a8c1a6592863dc7a`)
- This repository: [`cherwinyu/ButtonPoint`](https://github.com/cherwinyu/ButtonPoint)

The upstream project already provided a Windows reference implementation for RC003, including WinRT BLE, the ATVV voice protocol,
Windows Raw Input, SendInput, PortAudio audio output, Qt/QML settings pages, diagnostics, tests, and
the PyInstaller/Inno Setup build flow. This repository keeps and adapts those capabilities under GPL-3.0-only,
and made the following MoteDeck-oriented changes:

- The user-visible name of the upstream MoteDeck release is "MoteDeck"; its configuration directory, mutex, EXE, installer filename, and release artifacts
  continue to keep the internal `RemoteMic` / `RC003` compatibility identifiers;
- Adapted this repository's existing `LICENSE.md`, `COPYRIGHT.md`, and third-party notice files;
- Added Chinese documentation for installation, pairing, VB-CABLE configuration, button mapping, and troubleshooting;
- Kept the upstream failure-and-shutdown policy, privacy constraints, cross-platform protocol tests, and Windows CI checks;
- Continues to maintain the single-process desktop, button mapping, element navigation, input-method adaptation, and link diagnostics; see
  `CHANGELOG.md` for the detailed evolution, and `TESTING.md` for the scope already passed and items still pending. Historical acceptance does not replace verification of the current version.

The source still keeps `motedeck` as the internal Python package name, for compatibility with existing import, startup, and build entry points;
it is not the application name the user sees. Upstream source and its GPL license apply to the derived code in this directory.
[`LICENSE.md`](../../../LICENSE.md) at the repository root is the complete license distributed with the source.

## Private mouse-control customization (2026-11)

On top of MoteDeck 0.2.3 (GPL-3.0-only), a "Mouse control" page was added to start, stop, and configure a Mousemaster executable prepared by the user. This is not an official HZDavy release, and it does not ship Mousemaster with the package. The Mousemaster repository does not declare a license for the main program; the release page only describes the licenses of the Qt / QtJambi components in it. Therefore this build only invokes a `mousemaster.exe` already present on the machine.

The new code is still provided under GPL-3.0-only. ButtonPoint's configuration root is `%LOCALAPPDATA%\ClickPilot`, and the mutex and startup entries use private identifiers. The exact boundaries are in `docs/guides/private-mouse-control.md` in the source repository.

## Modification statement (GPL-3.0 §5(a))

### ButtonPoint modification statement (current repository)

The Windows RC003 client in this directory is a **modified version** of upstream [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) (which itself modifies [`nijez/open-voice-bridge`](https://github.com/nijez/open-voice-bridge)), and is declared as follows under GPL-3.0 section 5(a):

- Modifier: ButtonPoint contributors (`cherwinyu`). The modified repository is
  [`cherwinyu/ButtonPoint`](https://github.com/cherwinyu/ButtonPoint).
- Upstream baseline: [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) v0.2.3, with applicable fixes reviewed and selectively integrated from v0.2.3 through v0.2.8 (upstream `main` `2d45d5c52637a91ecc502cd3a8c1a6592863dc7a`).
- Modification dates: 2026-11 through 2026-12 (ongoing independent maintenance).
- Scope of modification: ButtonPoint rebranding and visual assets, optional Mousemaster mouse-control integration, WeChat IME (WeType) voice-input adaptation and long-utterance continuation, playback-unmute guard, application-scoped button profiles and mouse long-press actions, skin specification and templates (`skin-spec/`), optional `ButtonPoint2Vokie` plugin integration, Android Bluetooth controller companion (`mobile-controller/android/`), experimental Linux backend work, removal of upstream auto-updater and rescue-install flows, and isolated runtime/configuration paths (`%LOCALAPPDATA%\ClickPilot` preserved for upgrade compatibility). File-by-file differences can be compared against upstream `HZDavy/MoteDeck` and the commit history of this repository.
- License: both the upstream code and ButtonPoint's additions and modifications are distributed under `GPL-3.0-only`. The complete license is
  [`LICENSE.md`](../../../LICENSE.md) at the repository root. Original upstream copyright notices remain with their respective authors; see [`COPYRIGHT.md`](../../../COPYRIGHT.md).

### Upstream MoteDeck modification statement (historical, 2026-10)

The following upstream notice from [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) is preserved for provenance under GPL-3.0 section 5(a):

- Modifier: MoteDeck project maintainers (HZDavy). The upstream modified repository is
  [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck).
- Upstream baseline: the public source of the `apps/windows/rc003/` directory in the `nijez/open-voice-bridge` repository
  (the historical repository of the Windows implementation is
  [`ZSTDJan/windows-remote-mic-app`](https://github.com/ZSTDJan/windows-remote-mic-app)),
  as of the upstream `main` branch state when MoteDeck started the adaptation.
- Modification date: 2026-10.
- Scope of modification: the MoteDeck-oriented changes listed above; file-by-file differences can be compared between `nijez/open-voice-bridge` and `HZDavy/MoteDeck`.
- License: distributed under `GPL-3.0-only`. Original upstream copyright notices remain with the upstream authors.

## Other reference sources

- The manual scan-code table in `scripts/voice_hotkey_probe.py` refers to the modifier-key encoding and the 80-millisecond edge interval in
  [upstream v0.2.5 `send_input_windows.rs`](https://github.com/GetSayAll/remote-mic-app-windows/blob/v0.2.5/crates/sayall-windows/src/send_input_windows.rs).
  That script is used only for explicit diagnostics; it is not a runtime backend or packaged content.

- [`GetSayAll/remote-mic-app-windows`](https://github.com/GetSayAll/remote-mic-app-windows)
  v0.2.2, tag commit `1335b82b0028690340c7a604af058bf0e40958a0`: referred to its verified
  WeType fixed `Ctrl+Win` recipe, including independent STA session-level IME activation, a 50-millisecond wait on a cold switch, and
  an 80-millisecond per-edge interval for `SendInput`. The current Python implementation continues to use this repository's existing input rollback, physical-key precheck,
  HID tap/F5 interception, and cleanup-retry contract. It did not import that program's binaries or configuration system.

Facts about the RC003 ATVV UUID, control commands, IMA/DVI ADPCM decoding, and HID mapping are in
[`THIRD_PARTY_NOTICES.md`](../../../THIRD_PARTY_NOTICES.md) at the repository root. This branch does not depend on implementation files from another platform.

VB-CABLE is independent third-party software from VB-Audio, and is not part of this project's GPL code. The Windows build
scripts fetch the official installer only in explicit, hash-pinned steps; the application does not silently install or change the system's
default audio devices. Before using VB-CABLE, read the direction notes and license information in the Windows README.
The application starts the vendor installer through Windows `runas`/UAC only after the user explicitly confirms,
and its own process does not elevate.

WinUHid is likewise independent third-party software (cgutman/WinUHid, MIT license). The build scripts take
`WinUHid.dll` and the driver package (`WinUHidDriver.inf`/`WinUHidDriver.cat`/
`WinUHidDriver.dll`/`WinUHidCertificate.cer`) from the local driver-package directory, verify them, and ship them unmodified. The
"Driver management" dialog in button mapping runs the bundled
`install-winuhid.ps1` only after an explicit user click, through Windows' own UAC elevation flow (registering the `Root\WinUHid` device and installing the driver, or uninstalling it). ButtonPoint's
own process does not elevate, and it never silently installs the driver. When the driver is not installed, the SendInput backend is kept.

Interception is likewise independent third-party software (oblitum/Interception). The build scripts fetch the official release package with a pinned hash,
and ship the official command-line installer `install-interception.exe` unmodified.
The "Driver management" dialog in button mapping starts that installer (`/install` or `/uninstall`) only after an explicit user click, through Windows' own UAC
elevation flow. ButtonPoint's own process does not elevate,
and it never silently installs the driver. When the driver is not installed, the SendInput backend is kept.

Sogou and other speech-input programs chosen by the user are likewise independent third-party software. They are not part of this project, and they are not
packaged with ButtonPoint. Optional speech-program management only discovers or starts programs already present on the machine. An administrator
launch must be explicitly chosen by the user and go through Windows UAC; ButtonPoint's own process does not elevate because of it.

## 2026-11-17 private upstream-feature integration

Applicable fixes from HZDavy/MoteDeck v0.2.3 through v0.2.8 were brought back onto the existing ButtonPoint customization. The review scope included upstream main `2d45d5c52637a91ecc502cd3a8c1a6592863dc7a`. Original authors' copyright and GPL-3.0-only are retained. The upstream motedeck package name and core module split were adopted, with compatibility forwarding for the old package kept. Official configuration migration was changed to private-directory migration only. Application updates and rescue install were removed as requested by the user. The full scope, modification statement, and unverified items are in the integration record in the history documentation.
