# Third-party notices

This repository is licensed as `GPL-3.0-only`. The Windows binary also carries
the components listed below under their own licenses. Full license texts shipped
with the installer and portable archive are under `THIRD_PARTY_LICENSES/`.
Corresponding-source information for Qt for Python is recorded in
`THIRD_PARTY_SOURCE.md`.

## Frozen Python and audio runtime

### CPython 3.12.10

- Project: CPython
- Source: <https://www.python.org/downloads/source/>
- License: Python Software Foundation License
- Distributed form: Python interpreter DLLs and standard-library modules
- License text: `THIRD_PARTY_LICENSES/Python-3.12/LICENSE.txt`

### OpenSSL 3

- Project: OpenSSL
- Source: <https://github.com/openssl/openssl>
- License: Apache License 2.0
- Distributed form: OpenSSL runtime DLLs brought in by CPython and Qt
- License text: `THIRD_PARTY_LICENSES/OpenSSL-3/LICENSE.txt`

The exact OpenSSL file versions are checked from the final Windows artifact;
they may differ between the CPython and Qt runtime trees.

### PySide6 Essentials, Shiboken6 and Qt 6.11.1

- Packages: `PySide6-Essentials==6.11.1`, `shiboken6==6.11.1`
- Projects: Qt for Python and Qt
- Sources: <https://code.qt.io/cgit/pyside/pyside-setup.git/> and
  <https://code.qt.io/cgit/qt/qt5.git/>
- License choices published by Qt for Python: `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`
- Distributed form: PySide/Shiboken extension modules, replaceable Qt DLLs,
  plugins and QML modules in the one-directory application
- License texts: `THIRD_PARTY_LICENSES/Qt-PySide6-6.11.1/`

This project uses the open-source Qt for Python distribution and does not claim
a commercial Qt license. The application itself is GPL-3.0-only. Exact source
archives, hashes and corresponding-source download locations are
recorded in `THIRD_PARTY_SOURCE.md`.

### NumPy

- Package: `numpy==2.4.3`
- Source: <https://github.com/numpy/numpy>
- License expression: `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`
- Distributed form: Python modules and native numerical libraries
- Main license text: `THIRD_PARTY_LICENSES/NumPy-2.4.3/LICENSE.txt`

PyInstaller also preserves NumPy's complete package license tree under
`程序文件/numpy-2.4.3.dist-info/licenses/` in current frozen applications.

### python-sounddevice and PortAudio

- Package: `sounddevice==0.5.5`
- Source: <https://github.com/spatialaudio/python-sounddevice>
- License: MIT
- License text: `THIRD_PARTY_LICENSES/sounddevice-0.5.5/LICENSE.txt`
- Runtime library: PortAudio
- PortAudio source: <https://github.com/PortAudio/portaudio>
- PortAudio license: MIT
- PortAudio license text: `THIRD_PARTY_LICENSES/PortAudio/LICENSE.txt`

Only the normal non-ASIO PortAudio DLL is required and distributed. The
separately supplied ASIO-enabled DLL is excluded from the PyInstaller output.

### pywinrt projections

The following packages are all version 3.2.1 and licensed under MIT:

- `winrt-runtime==3.2.1`
- `winrt-Windows.Devices.Bluetooth==3.2.1`
- `winrt-Windows.Devices.Bluetooth.GenericAttributeProfile==3.2.1`
- `winrt-Windows.Devices.Enumeration==3.2.1`
- `winrt-Windows.Storage.Streams==3.2.1`
- `winrt-Windows.Foundation==3.2.1`
- `winrt-Windows.Foundation.Collections==3.2.1`

Source: <https://github.com/pywinrt/pywinrt>. License text:
`THIRD_PARTY_LICENSES/pywinrt-3.2.1/LICENSE.txt`.

### Frida Python bindings and Frida Gadget

- Package and release: `frida==17.15.3`
- Project: Frida
- Source: <https://github.com/frida/frida>
- License: wxWindows Library Licence, Version 3.1
- License text: `THIRD_PARTY_LICENSES/Frida-17.15.3/COPYING.txt`
- Gadget asset: `frida-gadget-17.15.3-windows-x86_64.dll.xz`
- Gadget SHA-256: `B566D70189B6D551AD8F4E0BEA24DE08A3D4C0F559BB35B2BDB67D45182240C2`

The Gadget archive is not committed to this repository. Candidate builds fetch
the pinned official asset and verify its hash before freezing it. Runtime
verifies the archive again before use.

### Windows UI Automation support

- Package: `uiautomation==2.0.29`
- Project: Python-UIAutomation-for-Windows
- Source: <https://github.com/yinkaisheng/Python-UIAutomation-for-Windows>
- License: Apache License 2.0
- License text: `THIRD_PARTY_LICENSES/uiautomation-2.0.29/LICENSE.txt`

- Package: `comtypes==1.4.16`
- Source: <https://github.com/enthought/comtypes>
- License: MIT
- License text: `THIRD_PARTY_LICENSES/comtypes-1.4.16/LICENSE.txt`

### Supporting Python packages

- `pefile==2024.8.26`, MIT (Chromecast HID symbol parsing):
  `THIRD_PARTY_LICENSES/pefile-2024.8.26/LICENSE.txt`
- `cffi==2.1.1`, MIT-0:
  `THIRD_PARTY_LICENSES/cffi-2.1.1/LICENSE.txt`
- `pycparser==3.0`, BSD-3-Clause:
  `THIRD_PARTY_LICENSES/pycparser-3.0/LICENSE.txt`
- `typing_extensions==4.16.0`, PSF-2.0:
  `THIRD_PARTY_LICENSES/typing_extensions-4.16.0/LICENSE.txt`

These packages are included only when reached by the frozen runtime import
graph. The final artifact remains the source of truth for what was distributed.

### PyInstaller

- Build package: `pyinstaller==6.21.0`
- Source: <https://github.com/pyinstaller/pyinstaller>
- License: GPL-2.0-or-later with the PyInstaller bootloader exception
- License text: `THIRD_PARTY_LICENSES/PyInstaller-6.21.0/COPYING.txt`

PyInstaller is used to build the application. Its bootloader exception permits
distribution of the resulting application under this project's GPL-3.0-only
license.

### Cython and setuptools

- Build package: `cython==3.2.8`
- Source: <https://github.com/cython/cython>
- License: Apache-2.0
- Build package: `setuptools==84.1.0`
- Source: <https://github.com/pypa/setuptools>
- License: MIT

Cython and setuptools are build-time tools used to compile the selected RC003
permission modules. They are not bundled as runtime packages in the Windows
application; the generated extension modules remain part of this project's
GPL-3.0-only corresponding source and binary distribution.

## Upstream protocol and implementation sources

### open-voice-bridge Windows implementation

- Project: `nijez/open-voice-bridge`
- Source: <https://github.com/nijez/open-voice-bridge>
- License: GNU General Public License v3.0 only (`GPL-3.0-only`)

The Windows RC003 implementation in `apps/windows/rc003` is adapted from the
upstream Windows client. Attribution and local changes are summarized in
`apps/windows/rc003/ATTRIBUTION.md`.

### remote-bridge-hub

- Project: `xxb26553663-star/remote-bridge-hub`
- Source: <https://github.com/xxb26553663-star/remote-bridge-hub>
- Reference revision: `8a93f321ac71a602300c6cd77f7256fa4b63068e`
- License: GNU General Public License v3.0 only (`GPL-3.0-only`)

The Xiaomi RC003 ATVV UUIDs, microphone command behavior, IMA/DVI ADPCM
decoding order, capability parsing and HID usage mapping are protocol
references for this Windows client. No upstream customer data or commercial
branding is included.

## Separately licensed assets and software

### RC003 product photo

The bundled file `Resources/RC003-remote-photo.png` was independently created
by the repository maintainer from a personally owned RC003 product. It is
licensed under GPL-3.0-only with the rest of this repository. Product names,
appearance and visible third-party marks remain the property of their
respective owners and are shown only to identify compatible hardware.

### VB-CABLE

- Project: VB-Audio VB-CABLE
- Source and donation page: <https://vb-audio.com/Cable/>
- Package: `VBCABLE_Driver_Pack45.zip`
- License: VB-Audio Donationware / vendor terms; not GPL code

The `fetch-vb-cable.ps1` build helper downloads the official unmodified Basic
package and verifies its pinned SHA-256. The bundle never includes the paid
A+B/C+D products. The client does not re-license or silently install VB-CABLE,
and it never changes the Windows system default input/output device; audio is
written only to an explicitly selected endpoint. Installation starts only after
an explicit user action and Windows UAC confirmation. The installation action
does not elevate the main process itself; users may have started the application
as administrator under the current public-version workaround. It never reports a driver install as
successful merely because a process was launched. Users may obtain the same
package directly from VB-Audio and are encouraged to support the vendor through
its Donationware model.

### WinUHid

- Project: WinUHid (cgutman/WinUHid)
- Source: <https://github.com/cgutman/WinUHid>
- License: MIT, Copyright (c) 2025 Cameron Gutman
- Bundled client library: `WinUHid.dll` (x64)
- Bundled driver package: `WinUHidDriver.inf`, `WinUHidDriver.cat`,
  `WinUHidDriver.dll`, `WinUHidCertificate.cer`

WinUHid is distributed as source; upstream publishes no prebuilt binary. The
driver package is built once from the unmodified upstream sources on a machine
with the Windows Driver Kit and copied into the ignored third-party directory by
`build/fetch-winuhid.ps1`, which only verifies and copies the files - it never
downloads or compiles anything and the files are shipped unmodified.

The WinUHid device is a user-mode (UMDF) driver bound to a root-enumerated
`Root\WinUHid` device. Installing it is a separate one-time, machine-wide
administrator action: the settings window's driver manager only offers an
explicit "安装/卸载" button that launches the bundled `install-winuhid.ps1`
through Windows' own administrator-elevation verb, and the user confirms the
UAC prompt. Nothing is installed or removed without that click, the application
never elevates its own process, and it never reports a driver install as
successful merely because a process was launched. When the driver is absent the
WinUHid backend stays disabled and the application falls back to `SendInput`.

### Interception

- Project: Interception (oblitum/Interception)
- Source: <https://github.com/oblitum/Interception>
- Package: `Interception 1.0.1` (`Interception.zip`)
- Archive SHA-256: `AD038963D6413055765128B0B931F6E765147C9916DBA79E65D872B261F9AF10`
- Bundled client library: `interception.dll` (x64)
- DLL SHA-256: `AB88164C11B1B48488772D4C3BFAA4509D5B0AE9DBC5A691DC4F96F0260443C8`
- Bundled command-line installer: `install-interception.exe` (official installer, unmodified)
- Installer SHA-256: `E137863A79DA797F08E7A137280FF2A123809044A888FD75CE9C973198915ABE`
- License: LGPL-3.0 for non-commercial use; a separate commercial license is
  required for commercial use (`licenses/non-commercial-usage/LGPL 3.0.txt`
  and `licenses/commercial-usage/Interception.pdf` shipped inside the official
  archive)

The `fetch-interception.ps1` build helper downloads the official unmodified
release archive and verifies its pinned SHA-256 before extracting the x64
client library and the official command-line installer. The Interception kernel
driver is a separate one-time, machine-wide administrator install with a reboot.
The application never installs it silently: the settings window's driver manager
only offers an explicit "安装/卸载" button that launches the bundled,
hash-verified official installer (`/install` or `/uninstall`) through Windows'
own administrator-elevation verb, and the user confirms the UAC prompt. Nothing
is installed or removed without that click, and the application never reports a
driver install as successful merely because a process was launched. When the
driver is absent the optional Interception backend stays disabled and the
application falls back to `SendInput`.

### wetype-audio-guard eligibility reference

- Project: wetype-audio-guard
- Source: <https://github.com/epanodos/wetype-audio-guard>
- Pinned commit: `128b90ca7beb6bbee1ff9b7495f0afef9a6255c3`
- License: MIT
- Copyright (c) 2026 epanodos
- License text: `THIRD_PARTY_LICENSES/wetype-audio-guard/LICENSE.txt`

The public files `Guard.ps1` and `CoreAudio.cs` at that commit only name Chrome
and Edge. They poll every 100 ms. Their two-second window is an observation
window while capture is already active, not a wait inserted before the hotkey.
This repository does not vendor, run, or redistribute those two scripts.

ButtonPoint keeps the pinned commit and the full MIT text because the playback
eligibility idea (an already audible, not-muted, volume-above-zero render
session) is the referenced strategy. The product implementation is separate
event-driven native Windows code plus Python, owned by this GPL-3.0-only
project. It must subscribe to a baseline before the WeType hold hotkey is
delivered and restore on `OnSimpleVolumeChanged`. Periodic polling is not
allowed. Verification status for the native Windows probe, meeting media processes, and
additional browsers is tracked separately in `docs/development/field-acceptance.md`;
this third-party notice records only license provenance and software boundaries.
New configurations and configurations without this preference default to on. An
explicitly saved off preference is preserved.

Source, probes, tests, licenses and build inputs for this feature ship with a
clone of this repository. The Windows installer and portable archive copy
`THIRD_PARTY_LICENSES/`, including this MIT text, next to the compiled
application. Running the program does not download wetype-audio-guard or this
playback component from the network. The project license remains
`GPL-3.0-only`.

## Microsoft runtime components

The frozen Windows application may include Microsoft Universal C Runtime and
Visual C++ runtime DLLs redistributed under Microsoft's applicable runtime
terms. They are not part of this project's GPL source code.

### Pillow

- Runtime and tooling dependency: `Pillow==13.0.0` (skin PNG validation, encoding, and native drawing)
- Distribution: Pillow's installed Windows wheel modules and dependent libraries used by the frozen build
- Project and source: <https://github.com/python-pillow/Pillow>
- License: MIT-CMU; license text: `THIRD_PARTY_LICENSES/Pillow-13.0.0/LICENSE`

### Android Compose UI testing

- Direct test dependency: `androidx.compose.ui:ui-test-junit4:1.8.0`, resolved through the existing `2025.04.01` Compose BOM
- Project and source: <https://developer.android.com/develop/ui/compose/testing>
- License: Apache-2.0
- Distribution: Android local JVM test tooling. Its Compose UI test modules and AndroidX Test transitives stay in the test classpath.
