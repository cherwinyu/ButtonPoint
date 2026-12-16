# Contributing

Thank you for contributing to ButtonPoint. The main application's maintenance entry point is [RC003](apps/windows/rc003/README.md).
See the [build guide](docs/development/public-build.md), [Android guide](mobile-controller/android/README.md) and [experimental Linux notes](apps/windows/rc003/LINUX.md).

## Reporting issues

Search existing issues first and confirm that the problem still reproduces in the latest candidate or current source. Use the issue template for ordinary problems; report security vulnerabilities privately under [`SECURITY.md`](SECURITY.md).

Include the following in an issue report:

- The release tag or commit, and whether you use the installed or portable edition.
- Your Windows version, RC003 pairing state, and relevant host software.
- Minimal reproduction steps, the actual result, and the expected result.
- Relevant checks already performed and their actual results.

Do not upload real Bluetooth addresses, HID paths, complete user configurations, personal absolute paths, or unredacted logs.

## Local development

See the [Windows source-run guide](docs/guides/run-from-source.md) to start the settings interface.

In Windows PowerShell, enter `apps/windows/rc003`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -p 'test_*.py' -v
```

A full build, hardware acceptance, and release are not default steps for every change. Choose verification depth using
[`VALIDATION-AND-DELIVERY.md`](apps/windows/rc003/VALIDATION-AND-DELIVERY.md).
Physical RC003 behavior, voice input, audio endpoints, and long-running operation still require manual checks.

## Product name and compatibility

Use **ButtonPoint** for current product text, public build entry points and new artifacts. Preserve official MoteDeck and private repository references when they identify those projects, and keep original filenames in historical build evidence.

The Windows installer AppId, program and configuration roots, startup ownership and taskbar identity retain their established values. Android retains its application ID, component namespace and intent identifiers. Existing bridge headers, skin format identifiers and supported environment variables remain compatible. Validate upgrade ownership before migrating old shortcuts and executable paths. See the [public build guide](docs/development/public-build.md) for the current entry points.

## Versioning

For an ordinary batch, increment the patch component in [Windows VERSION](apps/windows/rc003/src/motedeck/VERSION) from the actual base commit once. Keep the pre-1.0 version line until the first release is explicitly approved. Preserve the Android application ID and use a monotonically increasing versionCode for Android delivery.

## Submitting changes

- Keep each change focused on a clear problem; do not refactor unrelated modules along the way.
- When adding dependencies, update pinned versions, `THIRD_PARTY_NOTICES.md`, and license gates together.
- Do not commit user data, logs, build directories, downloaded third-party binaries, or signing material.
- Add automated tests for behavior changes. Mark unverified hardware behavior explicitly as a checkpoint awaiting physical testing.
- Describe the problem, approach, verification results, and remaining manual checks in the pull request.

By submitting code or documentation, contributors confirm that they have the right to provide it and agree to release it under the project's current `GPL-3.0-only` license. Preserve original licenses and attribution for third-party code and assets.

## Contributor list

The README's Contributors section is maintained by [all-contributors](https://allcontributors.org/). Comment in any issue or PR:

```text
@all-contributors please add @username for bug
```

Common contribution types include `bug` (issue reports), `ideas`, `code`, `doc`, `design`, `test`, and `review`. You can specify several at once. The bot opens a pull request; the contributor appears in the list only after it is merged.
