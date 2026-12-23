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

Control a Windows PC with compatible Bluetooth remotes or the ButtonPoint Android controller. Map button gestures, move the pointer and route voice to a supported desktop input host.

| Device or platform | Current scope |
| --- | --- |
| Xiaomi RC003 | Primary target for Windows button mapping, pointer control and voice. Individual setups require hardware acceptance. |
| Xiaomi RC001 and compatible Chromecast remotes | Selected device profiles and functions. Hardware and firmware coverage varies. |
| Android 8.0 and newer | Prototype Bluetooth controller with pairing, control requests, switching and Stop. |
| Linux | Experimental source support. |

## Start here

ButtonPoint currently provides source and build instructions. There are no published installers or prebuilt Android APKs. Start with [Windows source setup](docs/guides/run-from-source.md) and [first use](docs/guides/first-use.md), or build the [Android debug APK](docs/development/public-build.md) and follow the [pairing guide](docs/guides/android-bluetooth-control.md).

[Installation and FAQ](docs/guides/install-and-faq.md) · [Windows changelog](apps/windows/rc003/CHANGELOG.md) · [Source version](apps/windows/rc003/src/motedeck/VERSION)

![ButtonPoint button mapping page](docs/screenshots/buttonpoint-buttons.png)
![ButtonPoint voice settings page](docs/screenshots/buttonpoint-voice.png)

Screenshots show current screens with controlled Qt test data.

## Compatibility and known limits

ButtonPoint guards its audio and input handoff. An external WeType IME may still commit text after Stop if it already received the audio. The [field acceptance guide](docs/development/field-acceptance.md) tracks evaluation of real editor completion, Bluetooth devices and installed upgrades.

ButtonPoint is independently maintained and derived from MoteDeck. Each project has its own configuration and support channel. [MoteDeck releases](https://github.com/HZDavy/MoteDeck/releases) serve the upstream application. ButtonPoint is GPL-3.0-only and is unaffiliated with Xiaomi.

[Documentation](docs/README.md) · [Issues](https://github.com/cherwinyu/ButtonPoint/issues) · [Contributing](CONTRIBUTING.md) · [Private security reporting](SECURITY.md)

## Contributors

Filing issues, suggesting improvements, changing code, writing documentation, doing design work, and helping with testing all count as contributions. Thanks to everyone who has helped:

<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->
<!-- prettier-ignore-start -->
<!-- markdownlint-disable -->
<table>
  <tbody>
    <tr>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/Ultraw"><img src="https://avatars.githubusercontent.com/u/25666456?v=4&size=80" width="80px" height="80px" alt="Ultraw"/><br /><sub><b>Ultraw</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3AUltraw" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/vermouth587"><img src="https://avatars.githubusercontent.com/u/50365488?v=4&size=80" width="80px" height="80px" alt="vermouth587"/><br /><sub><b>vermouth587</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3Avermouth587" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/Auwuwu"><img src="https://avatars.githubusercontent.com/u/118379970?v=4&size=80" width="80px" height="80px" alt="Foodooo"/><br /><sub><b>Foodooo</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3AAuwuwu" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/SONNY-SUN-331"><img src="https://avatars.githubusercontent.com/u/279549537?v=4&size=80" width="80px" height="80px" alt="Sonny Sun"/><br /><sub><b>Sonny Sun</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3ASONNY-SUN-331" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/kumu-ze"><img src="https://avatars.githubusercontent.com/u/195470117?v=4&size=80" width="80px" height="80px" alt="枯木泽"/><br /><sub><b>枯木泽</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3Akumu-ze" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/yunxiujun"><img src="https://avatars.githubusercontent.com/u/72745658?v=4&size=80" width="80px" height="80px" alt="yunxiujun"/><br /><sub><b>yunxiujun</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3Ayunxiujun" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/lyxc135"><img src="https://avatars.githubusercontent.com/u/100792424?v=4&size=80" width="80px" height="80px" alt="lyxc135"/><br /><sub><b>lyxc135</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3Alyxc135" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/creasting"><img src="https://avatars.githubusercontent.com/u/48618471?v=4&size=80" width="80px" height="80px" alt="creasting"/><br /><sub><b>creasting</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3Acreasting" title="Bug reports">🐛</a></td>
    </tr>
    <tr>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/cnjingrui"><img src="https://avatars.githubusercontent.com/u/39755035?v=4&size=80" width="80px" height="80px" alt="cnjingrui"/><br /><sub><b>cnjingrui</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3Acnjingrui" title="Bug reports">🐛</a></td>
      <td align="center" valign="top" width="12.5%"><a href="https://github.com/shaofengye"><img src="https://avatars.githubusercontent.com/u/14912408?v=4&size=80" width="80px" height="80px" alt="shaofengye"/><br /><sub><b>shaofengye</b></sub></a><br /><a href="https://github.com/HZDavy/MoteDeck/issues?q=author%3Ashaofengye" title="Bug reports">🐛</a></td>
    </tr>
  </tbody>
  <tfoot>
    <tr>
      <td align="center" size="13px" colspan="8">
        <img src="https://raw.githubusercontent.com/all-contributors/all-contributors-cli/1b8533af435da9854653492b1327a23a4dbd0a10/assets/logo-small.svg">
          <a href="https://all-contributors.js.org/docs/en/bot/usage">Add your contributions</a>
        </img>
      </td>
    </tr>
  </tfoot>
</table>

<!-- markdownlint-restore -->
<!-- prettier-ignore-end -->

<!-- ALL-CONTRIBUTORS-LIST:END -->

---

## Open source and licensing

The code is released under [GPL-3.0-only](LICENSE.md). Third-party components and assets are used under their respective licenses and authorizations; see the [third-party notices](THIRD_PARTY_LICENSES/README.md) and [asset licenses](ASSET_LICENSES.md).

This project is for personal learning and exchange. It is unofficial software, unaffiliated with Xiaomi or Mijia, and is not authorized or endorsed by them. The interfaces used come from public materials and open-source projects, and may change with firmware or system updates. Use it only in compliance with local laws and software licenses.

---

## Upstream acknowledgements

The Windows RC003 client was adapted from [`nijez/open-voice-bridge`](https://github.com/nijez/open-voice-bridge) under GPL-3.0. The historical repository for the Windows implementation is [`ZSTDJan/windows-remote-mic-app`](https://github.com/ZSTDJan/windows-remote-mic-app). Thanks to the original authors; the complete attribution is in [ATTRIBUTION.md](apps/windows/rc003/ATTRIBUTION.md).

The implementation for Xiaomi Bluetooth Remote 2 (RC001), and model detection for Xiaomi Bluetooth Remote 2 / 2 Pro (match the Bluetooth name first, then read GATT `0x2A24`), draws on [`GetSayAll/remote-mic-app-windows`](https://github.com/GetSayAll/remote-mic-app-windows) (the SayAll Windows edition), contributed by [Echo](https://github.com/HD838A) (PR #7). Thanks for the public implementation.

The kernel driver used for driver-level injection is the third-party project [Interception](https://github.com/oblitum/Interception) (author [oblitum / Francisco Lopes](https://github.com/oblitum)). This project uses the unmodified `interception.dll` and `install-interception.exe` from the official release package (the official installer installs the original driver), under LGPL-3.0 for non-commercial use. License and verification details are in the [third-party notices](THIRD_PARTY_NOTICES.md).

Another optional driver-level injection backend is the third-party virtual HID driver [WinUHid](https://github.com/cgutman/WinUHid) (author [cgutman / Cameron Gutman](https://github.com/cgutman), MIT license). It turns reported keys into a real HID device, so long presses, chorded keys, and some programs that do not accept `SendInput` can work. Upstream publishes source only. The public development build uses `SendInput` by default and omits the optional WinUHid package. If an imported configuration selects WinUHid explicitly and ButtonPoint reports it unavailable, choose `SendInput` in Settings.

“Restore playback during voice input” references only the eligibility policy in [wetype-audio-guard](https://github.com/epanodos/wetype-audio-guard) at commit `128b90ca7beb6bbee1ff9b7495f0afef9a6255c3` (MIT, Copyright (c) 2026 epanodos). That commit's `Guard.ps1` and `CoreAudio.cs` cover only Chrome/Edge and poll every 100 ms. This repository neither bundles nor runs those scripts. The implementation is independent event-driven code. The full license is in the [third-party notices](THIRD_PARTY_NOTICES.md). The project itself remains GPL-3.0-only.

<table>
  <tr>
    <td width="116" align="center"><a href="https://github.com/nijez"><img src="https://avatars.githubusercontent.com/u/46086777?v=4" width="64px;" alt="nijez"/><br /><sub><b>nijez</b></sub></a><br /><sub>open-voice-bridge</sub></td>
    <td width="116" align="center"><a href="https://github.com/ZSTDJan"><img src="https://avatars.githubusercontent.com/u/166355097?v=4" width="64px;" alt="ZSTDJan"/><br /><sub><b>ZSTDJan</b></sub></a><br /><sub>windows-remote-mic-app</sub></td>
    <td width="116" align="center"><a href="https://github.com/HD838A"><img src="https://avatars.githubusercontent.com/u/126734171?v=4" width="64px;" alt="Echo"/><br /><sub><b>Echo</b></sub></a><br /><sub>remote-mic-app-windows</sub></td>
    <td width="116" align="center"><a href="https://github.com/oblitum"><img src="https://avatars.githubusercontent.com/u/1269815?v=4" width="64px;" alt="oblitum"/><br /><sub><b>oblitum</b></sub></a><br /><sub>Interception</sub></td>
    <td width="116" align="center"><a href="https://github.com/cgutman"><img src="https://avatars.githubusercontent.com/u/2695644?v=4" width="64px;" alt="cgutman"/><br /><sub><b>cgutman</b></sub></a><br /><sub>WinUHid</sub></td>
    <td width="116" align="center"><a href="https://github.com/QwenAudio"><img src="https://avatars.githubusercontent.com/u/167062371?v=4" width="64px;" alt="QwenAudio"/><br /><sub><b>QwenAudio</b></sub></a><br /><sub>SenseVoice</sub></td>
    <td width="116" align="center"><a href="https://github.com/csukuangfj"><img src="https://avatars.githubusercontent.com/u/5284924?v=4" width="64px;" alt="csukuangfj"/><br /><sub><b>csukuangfj</b></sub></a><br /><sub>SenseVoice models</sub></td>
  </tr>
</table>

Element navigation on the Buttons and Voice pages shares a source with the independent upstream project [`ZSTDJan/orthofocus`](https://github.com/ZSTDJan/orthofocus) (GPL-3.0-only). ButtonPoint includes the navigation code needed by its Windows client. Thanks to the upstream maintainers.
