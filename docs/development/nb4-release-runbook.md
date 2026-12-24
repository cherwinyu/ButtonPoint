# NB4 acceptance and signed v0.8.x release runbook

This runbook lists the repository-side steps for accepting a frozen ButtonPoint candidate on the NB4 Windows machine and preparing signed Windows and Android release artifacts. It does not authorize publication. Creating a tag, publishing a GitHub Release, installing on real machines, and using production signing keys each need the repository owner's explicit approval.

## Current baseline

- Windows source version: see [`apps/windows/rc003/src/motedeck/VERSION`](../../apps/windows/rc003/src/motedeck/VERSION). The current value is `0.8.105`. [CONTRIBUTING](../../CONTRIBUTING.md#versioning) increments the patch component once per ordinary batch and keeps the pre-1.0 line until the first release is approved, so the next batch version is `0.8.106`. The first public release version is the owner's decision.
- Android: `versionCode = 35`, `versionName = "0.2.22-prototype"`, production application ID `com.clickpilot.mobile`. Keep `versionCode` monotonically increasing for any delivered Android build.
- Formal release gate: `python apps/windows/rc003/build/check-release-readiness.py --enforce` requires `Release status: APPROVED` in [`ASSET_LICENSES.md`](../../ASSET_LICENSES.md) and `Release status: READY` in [`THIRD_PARTY_SOURCE.md`](../../THIRD_PARTY_SOURCE.md).
- Open acceptance trackers: [#7 WeType completion in real editors](https://github.com/cherwinyu/ButtonPoint/issues/7), [#8 device and Android field acceptance](https://github.com/cherwinyu/ButtonPoint/issues/8), [#9 Windows installation, upgrade and recovery](https://github.com/cherwinyu/ButtonPoint/issues/9).

## Signing material kept outside Git

| Artifact | Material | Where it is supplied |
| --- | --- | --- |
| Windows installer and runtime EXE | Authenticode code-signing certificate | Certificate store / hardware token selected by SHA-1 thumbprint in `BUTTONPOINT_WINDOWS_SIGN_THUMBPRINT`, or a PFX outside the repository in `BUTTONPOINT_WINDOWS_SIGN_PFX` with its password in `BUTTONPOINT_WINDOWS_PFX_PASSWORD` |
| Android release APK | Release keystore for `com.clickpilot.mobile` | `BUTTONPOINT_ANDROID_KEYSTORE`, `BUTTONPOINT_ANDROID_KEYSTORE_PASSWORD`, `BUTTONPOINT_ANDROID_KEY_ALIAS`, `BUTTONPOINT_ANDROID_KEY_PASSWORD`, or the Gradle properties `buttonpointReleaseKeystore`, `buttonpointReleaseKeystorePassword`, `buttonpointReleaseKeyAlias`, `buttonpointReleaseKeyPassword` in a Gradle user home outside the checkout |

Never commit certificates, keystores, passwords or `local.properties`. `*.jks`, `*.keystore`, `*.pfx` and `*.p12` are ignored by Git. If an earlier production Android build of `com.clickpilot.mobile` exists, reuse its signing key so upgrades keep signature continuity.

## 1. Freeze the candidate

1. Start from a clean checkout of the approved `main` commit and record its full SHA and tree.
2. Confirm the three CI checks (`Windows source checks`, `Android source checks`, `Linux compatibility`) passed for that SHA.
3. Run the release gate:

```powershell
python tools/check_public_source.py
python apps/windows/rc003/build/check-release-readiness.py --enforce
```

## 2. Build the unsigned Windows runtime and installer

```powershell
./apps/windows/rc003/build/fetch-frida-gadget.ps1
$sha = (git rev-parse HEAD).Trim()
./apps/windows/rc003/build/build-buttonpoint-candidate.ps1 -SourceCommit $sha -PythonExecutable <python.exe> -Build
./apps/windows/rc003/build/build-buttonpoint-installer.ps1 -SourceCommit $sha -PythonExecutable <python.exe> -CandidateDirectory <apps/windows/rc003/.build/buttonpoint-candidate-...> -CompilerPath <ISCC.exe> -Build
```

The candidate directory contains `buttonpoint-candidate.json`. The installer is written to `<candidate>/installer/ButtonPointSetup-<version>-unsigned.exe` with `buttonpoint-installer.json`. Both entries keep their unsigned checks.

## 3. Sign the Windows artifacts

```powershell
./apps/windows/rc003/build/sign-buttonpoint-release.ps1 -InstallerPath <candidate>/installer/ButtonPointSetup-<version>-unsigned.exe -CertificateThumbprint <sha1>
./apps/windows/rc003/build/sign-buttonpoint-release.ps1 -InstallerPath <candidate>/installer/ButtonPointSetup-<version>-unsigned.exe -CertificateThumbprint <sha1> -Sign
Get-AuthenticodeSignature <candidate>/installer/signed/ButtonPointSetup-<version>-signed.exe | Format-List Status, SignerCertificate, TimeStamperCertificate
```

The first command is a read-only preflight. With `-Sign`, the script copies the unsigned files, signs the copies with SHA-256 and an RFC 3161 timestamp, verifies them with `signtool verify /pa`, and writes `signed/buttonpoint-signing.json` with unsigned and signed SHA-256 values, signer subject and thumbprint. Pass runtime executables with `-AdditionalFiles` if they must be signed as well. If no signing certificate is available, keep the artifacts unsigned and state `unsigned` in the release notes and acceptance records.

## 4. Build the Android release APK

```powershell
$env:BUTTONPOINT_ANDROID_KEYSTORE = '<path outside the repository>'
$env:BUTTONPOINT_ANDROID_KEYSTORE_PASSWORD = '<from the secure store>'
$env:BUTTONPOINT_ANDROID_KEY_ALIAS = '<alias>'
$env:BUTTONPOINT_ANDROID_KEY_PASSWORD = '<from the secure store>'
Set-Location mobile-controller/android
./gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleRelease
& "$env:ANDROID_HOME/build-tools/35.0.0/apksigner.bat" verify --print-certs app/build/outputs/apk/release/app-release.apk
```

With all four values set, `assembleRelease` produces a signed `app-release.apk` for `com.clickpilot.mobile`. With none set, the release APK is unsigned. Setting only some of them stops the build.

## 5. NB4 acceptance order

Use the [field acceptance matrix](field-acceptance.md) and record each run with its single-run table: candidate SHA, tree, artifact SHA-256, signing type, device and host versions, and redacted results.

1. **#9 Windows installation, upgrade and recovery:** first install, same-identity upgrade with retained settings, interrupted install and `/RECOVER`, rollback, and uninstall. Record the installer SHA-256 and whether it is signed.
2. **#8 device and Android field acceptance:** RC003 first, then RC001 and applicable Chromecast functions; Android pairing, control request, handoff, revocation, stale input and sleep/reconnect.
3. **#7 WeType completion in real editors:** native and browser editors, delayed commits after Stop, wrong targets, retries and per-recording binding. `arm_external_ime` and `confirm_external_ime` in the control service are currently exercised by tests only; production wiring depends on a trustworthy per-recording editor completion signal observed on real editors.

## 6. Publication (owner approval required)

Only after the owner approves the version, signing status and acceptance results: create the tag on the frozen SHA, create the GitHub Release, upload the signed (or explicitly unsigned) installer and APK with a SHA-256 list, license files and notices, then update the source-only notes in the READMEs.
