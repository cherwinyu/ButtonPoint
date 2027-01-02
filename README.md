<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/buttonpoint-logo-dark.png">
    <img src="docs/brand/buttonpoint-logo.png" alt="ButtonPoint chair silhouette logo" width="128">
  </picture>
</p>

# ButtonPoint

English | [简体中文](README.zh-CN.md)

[![Windows checks](https://github.com/cherwinyu/ButtonPoint/actions/workflows/windows-rc003-ci.yml/badge.svg?branch=main)](https://github.com/cherwinyu/ButtonPoint/actions/workflows/windows-rc003-ci.yml)
[![Android checks](https://github.com/cherwinyu/ButtonPoint/actions/workflows/android-ci.yml/badge.svg?branch=main)](https://github.com/cherwinyu/ButtonPoint/actions/workflows/android-ci.yml)
[![Linux checks](https://github.com/cherwinyu/ButtonPoint/actions/workflows/linux-compatibility.yml/badge.svg?branch=main)](https://github.com/cherwinyu/ButtonPoint/actions/workflows/linux-compatibility.yml)
[![License: GPL-3.0-only](https://img.shields.io/badge/License-GPL--3.0--only-blue.svg)](LICENSE.md)

Control a Windows PC with compatible Bluetooth remotes or the ButtonPoint Android companion controller. Map single, double, and long-press button actions, move the pointer through optional Mousemaster integration, and route remote voice input to supported desktop input flows.

> **Recommended input method: WeChat IME (WeType).** ButtonPoint includes dedicated voice adaptation for WeChat IME, including voice-button activation, long-utterance continuation buffering (`WeTypeMicProbe.exe`), and the playback-unmute guard during voice input. WeType is installed separately by the user; ButtonPoint is not affiliated with Tencent or WeType. Real-editor verification on Notepad and Microsoft Edge passed on `0.8.105` ([#7](https://github.com/cherwinyu/ButtonPoint/issues/7)); WeType must be the currently active Windows input method in the target editor so `wetype_update.exe` is running before capture routing engages.

> **Current distribution (source-only):** ButtonPoint currently has **0 GitHub Releases** — there are no published Windows installers or prebuilt Android APKs yet. Run Windows from source or build the local Android debug APK using the steps below.

| Device or platform | Current scope |
| --- | --- |
| Xiaomi Bluetooth Remote 2 Pro (RC003) | Primary target for Windows button mapping, pointer control, and voice input. Individual setups require hardware acceptance. |
| Xiaomi Bluetooth Remote 2 (RC001) & compatible Chromecast remotes | Selected device profiles and functions; hardware and firmware coverage varies. |
| Android 8.0+ phones | Prototype Bluetooth controller with pairing, control requests, handoff switching, and Stop (source build of debug APK). |
| Linux | Experimental source support ([LINUX.md](apps/windows/rc003/LINUX.md)); hardware and desktop parity are not accepted yet. |

## Upstream origin and derivative work

ButtonPoint is an **independently maintained derivative** of [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) (based on MoteDeck 0.2.3, with applicable fixes selectively reviewed through v0.2.8 / upstream `main` `2d45d5c`), which itself adapts the Windows RC003 client from [`nijez/open-voice-bridge`](https://github.com/nijez/open-voice-bridge). ButtonPoint is **not** an official MoteDeck release and maintains its own configuration, branding, documentation, and issue tracker. Official upstream builds remain at [MoteDeck Releases](https://github.com/HZDavy/MoteDeck/releases).

- **License & attribution:** Continues upstream `GPL-3.0-only` ([LICENSE.md](LICENSE.md)). Original upstream copyright notices are preserved in [COPYRIGHT.md](COPYRIGHT.md), and ButtonPoint's GPL-3.0 §5(a) modification statement is in [apps/windows/rc003/ATTRIBUTION.md](apps/windows/rc003/ATTRIBUTION.md).
- **Key additions and changes in ButtonPoint:**
  - ButtonPoint branding and chair-silhouette icon set (upstream tray-badge/icon-selector modes removed).
  - Application-scoped button profiles, mouse long-press actions, and optional local Mousemaster pointer control.
  - WeChat IME (WeType) voice adaptation, long-utterance continuation buffering (`WeTypeMicProbe.exe`), and event-driven playback-unmute guard.
  - Cross-platform skin specification, CLI builder/validator, and Windows/Android skin preview & import (`skin-spec/`).
  - Optional isolated Vokie plugin (`ButtonPoint2Vokie` under `plugins/MoteDeck2Vokie`), Android Bluetooth controller prototype (`mobile-controller/android`), and experimental Linux backend work.
  - Upstream application auto-updater and rescue-install flows have been removed.
- **Coexistence constraint:** ButtonPoint isolates its configuration root and single-instance mutexes from official MoteDeck, **but it cannot run its remote service at the same time as official MoteDeck**. If official MoteDeck is running, ButtonPoint refuses to start the remote service.

## Components, accessories, and integrations

| Component / Accessory | Role | Source & how to obtain |
| --- | --- | --- |
| Compatible Bluetooth remotes (RC003 / RC001 / Chromecast) | Physical button and voice-capture hardware | User-supplied hardware; pair in Windows Bluetooth settings first. |
| Android controller (`mobile-controller/android`) | Phone as a Bluetooth controller | Built in this repository (source only; build local debug APK via [public-build.md](docs/development/public-build.md)). |
| [Mousemaster](docs/guides/private-mouse-control.md) | Pointer movement from remote D-pad | **External software**, installed by user. ButtonPoint only launches and configures a local `mousemaster.exe` (not bundled). |
| WeChat IME (WeType) & `WeTypeMicProbe` | Desktop voice dictation and long-utterance continuation | WeType is **external software** installed by user. Continuation logic and C# probe source are built into this repo ([WeTypeAutoContinuation](plugins/WeTypeAutoContinuation/README.md)); Windows source runs auto-compile `WeTypeMicProbe.exe` under `apps/windows/rc003/.build/wetype_probe/`. |
| VB-CABLE (Basic) | Virtual audio route for voice input and WeType continuation | **External donationware** by VB-Audio, installed by user (packaging scripts also support explicit, hash-pinned `fetch-vb-cable.ps1` with UAC confirmation; never silently installed). |
| Frida Gadget | Native helper used by the administrator button component | Fetched with SHA-256 verification via `apps/windows/rc003/build/fetch-frida-gadget.ps1` (not committed in Git). |
| Interception / WinUHid (optional) | Optional driver-level key injection backends | **External third-party drivers**. Default source build uses `SendInput`; optional driver setup requires explicit user click + UAC. |
| `ButtonPoint2Vokie` ([integration notes](plugins/MoteDeck2Vokie/PRIVATE-INTEGRATION.md)) | Optional Vokie plugin with isolated ButtonPoint paths | Built in this repository under `plugins/MoteDeck2Vokie`; packaged and installed manually into your own Vokie setup. |
| Skins ([skin-spec/README.md](skin-spec/README.md)) | Custom light/dark appearance templates for Windows and Android | Built in this repository (`skin-spec/`), with built-in preview and import. |

ButtonPoint is unofficial software and is not affiliated with, authorized by, or endorsed by Xiaomi, Mijia, Tencent/WeType, VB-Audio, Mousemaster, or Vokie.

## Prerequisites and start here

**Prerequisites (Windows):**
- **OS:** 64-bit Windows 10 1809 or later.
- **Bluetooth pairing:** Pair your compatible remote in **Windows Settings → Bluetooth & devices** before selecting it in ButtonPoint.
- **Administrator component & UAC:** Enabling the administrator button component or installing optional drivers triggers an explicit Windows UAC prompt; ButtonPoint's main process does not elevate.
- **Voice input (optional):** **WeChat IME (WeType) is the recommended input method** for remote voice input. Install classic **VB-CABLE (Basic)** if you route remote audio to WeType or enable long-utterance continuation.

**Quick start (source-only):**
1. **Windows desktop app:** Follow the [Windows source setup guide](docs/guides/run-from-source.md) to prepare Python and launch ButtonPoint Settings.
2. **Pair and configure:** Follow [First use](docs/guides/first-use.md) to select your paired remote, map buttons, and configure voice routing.
3. **Android companion (optional):** Build the local debug APK with [Development builds](docs/development/public-build.md), then pair via the [Android Bluetooth control guide](docs/guides/android-bluetooth-control.md).
4. **Upgrade, verify, or troubleshoot:** See [Installation and FAQ](docs/guides/install-and-faq.md).

[Documentation index](docs/README.md) · [Installation and FAQ](docs/guides/install-and-faq.md) · [Windows changelog](apps/windows/rc003/CHANGELOG.md) · [Source version](apps/windows/rc003/src/motedeck/VERSION) · [Issues](https://github.com/cherwinyu/ButtonPoint/issues) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

![ButtonPoint button mapping page](docs/screenshots/buttonpoint-buttons.png)
![ButtonPoint voice settings page](docs/screenshots/buttonpoint-voice.png)

*Screenshots are rendered from ButtonPoint's Qt interface using controlled test data.*

## Compatibility, legacy identifiers, and known limits

- **Preserved `ClickPilot` identifiers (upgrade compatibility):** ButtonPoint was previously developed under the internal name `ClickPilot`. To avoid breaking existing user settings, Android pairings, and skins during upgrades, three compatibility identifiers remain unchanged:
  - Windows configuration root: `%LOCALAPPDATA%\ClickPilot`
  - Android application ID: `com.clickpilot.mobile`
  - Legacy skin package extension: `.clickpilotskin`
  See [Installation and FAQ](docs/guides/install-and-faq.md) for details.
- **External IME commit timing:** ButtonPoint guards its own audio and input handoff, but an external WeType IME may still commit already-received speech after Stop. Real-editor verification, Bluetooth device checklists, and installer acceptance are tracked in [field-acceptance.md](docs/development/field-acceptance.md) *(currently maintained in Chinese as the physical-device acceptance log)*.

## Open source, licensing, and upstream acknowledgements

ButtonPoint source code is released under [GPL-3.0-only](LICENSE.md). Third-party components and visual assets remain under their respective licenses and authorizations; see [COPYRIGHT.md](COPYRIGHT.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), [THIRD_PARTY_LICENSES/README.md](THIRD_PARTY_LICENSES/README.md), and [ASSET_LICENSES.md](ASSET_LICENSES.md). Hardware and OS interfaces used by this project come from public documentation and open-source work and may change with firmware or OS updates; use this software in compliance with applicable laws and licenses.

Thanks to the upstream and third-party projects that ButtonPoint builds on or integrates with:

- [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) — direct upstream GPL-3.0-only Windows RC003 foundation (0.2.3 baseline and selective fixes through v0.2.8).
- [`nijez/open-voice-bridge`](https://github.com/nijez/open-voice-bridge) & historical [`ZSTDJan/windows-remote-mic-app`](https://github.com/ZSTDJan/windows-remote-mic-app) — original GPL-3.0-only Windows RC003 implementation; see [ATTRIBUTION.md](apps/windows/rc003/ATTRIBUTION.md).
- [`GetSayAll/remote-mic-app-windows`](https://github.com/GetSayAll/remote-mic-app-windows) (contributed by [Echo / HD838A](https://github.com/HD838A)) — reference for RC001 support, GATT `0x2A24` model detection, and WeType hotkey timing.
- [Interception](https://github.com/oblitum/Interception) (LGPL-3.0 non-commercial) & [WinUHid](https://github.com/cgutman/WinUHid) (MIT) — optional third-party driver-level key-injection backends.
- [wetype-audio-guard](https://github.com/epanodos/wetype-audio-guard) (MIT, commit `128b90ca7beb6bbee1ff9b7495f0afef9a6255c3`) — playback-eligibility strategy reference for "Restore playback during voice input" (re-implemented independently in event-driven native/Python code under GPL-3.0-only).
