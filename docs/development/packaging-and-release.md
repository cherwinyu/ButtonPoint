# ButtonPoint builds and releases

Use the [development build guide](public-build.md) for the Windows runtime or Android debug APK. Define the source SHA, inputs and output directory before building. Keep artifact hashes, build logs and test results with that SHA.

## Windows and Android development artifacts

- The [independent Windows candidate entry](buttonpoint-candidate-source-entry.md) checks the clean public tree and distribution receipt, then runs source and native suites, helper validation and frozen smoke when invoked with `-Build`. It produces an unsigned runtime.
- The Android debug APK uses the local debug certificate and the separate debug package ID. The production application ID is preserved. Install and upgrade tests use separately authorized environments.
- Source CI runs automated tests. For a full validation at a frozen SHA, use the development build entry once and retain its tests and build logs.

Internal Windows runtime builds follow the [runtime isolation guide](../guides/private-mouse-control.md). Upstream packaging scripts retain their original protections and identity.

## Installer and formal release

The ButtonPoint [installer source](../../apps/windows/rc003/installer/ButtonPointSetup.iss) uses a stable ButtonPoint AppId. The [installer build entry](../../apps/windows/rc003/build/build-buttonpoint-installer.ps1) requires the same verified runtime and compares its complete contents with its receipt. Use explicit authorization for compilation, signing, installation, driver operations or publication. Verify first install, same-identity upgrade, rollback and configuration retention separately.

The [NB4 acceptance and signed release runbook](nb4-release-runbook.md) lists signing inputs kept outside Git, the separate Windows signing step, optional Android release signing, and the acceptance order. The development build entries keep producing unsigned artifacts.

A formal release requires an approved version, release and distribution checks, complete third-party source and licenses, build provenance, and the applicable operating-system, hardware, and installed-product evidence. Keep attribution, copyright, notices and the GPL-3.0-only license with release artifacts. Preserve upstream naming and history where cited.

The public repository's Issues and private vulnerability reporting are the feedback paths. See [Contributing](../../CONTRIBUTING.md) and [Security](../../SECURITY.md).
