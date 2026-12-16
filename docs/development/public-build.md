# Build and test ButtonPoint

Use a clean checkout. Keep local SDK configuration, cached dependencies, logs and signing material outside Git. The commands below use network access for the initial dependency preparation. Add Gradle's `--offline` only after all dependencies resolve on this machine.

## Windows

Install [Python 3.12 x64](https://www.python.org/downloads/) and [Visual Studio Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) with Desktop development with C++, MSVC x64/x86 tools and the Windows SDK. Use the x64 Developer PowerShell and check that `cl.exe` resolves there.

From the checkout root:

```powershell
py -3.12 -m venv .venv
$python = (Resolve-Path .venv/Scripts/python.exe).Path
& $python -m pip install -r apps/windows/rc003/requirements-dev.txt
./apps/windows/rc003/build/fetch-frida-gadget.ps1
$source = git rev-parse HEAD
./apps/windows/rc003/build/build-buttonpoint-candidate.ps1 -SourceCommit $source -PythonExecutable $python -Build
```

The gadget preparation script retrieves the versioned upstream archive and checks its pinned SHA-256. Leave the optional driver staging directory empty. The candidate command runs the source and Cython suites, checks the native helper, builds the unsigned runtime, and exercises frozen-program smoke checks. Find per-stage logs and the runtime receipt under `apps/windows/rc003/.build/buttonpoint-candidate-*/`. Test-only commands are in [Contributing](../../CONTRIBUTING.md).

## Android

Install JDK 17 and the Android SDK. Use SDK Manager to install Android SDK Platform 35, Build Tools 35 and Platform Tools. Set `JAVA_HOME` and `ANDROID_HOME` or configure the SDK in Android Studio. The tracked Gradle wrapper verifies the wrapper distribution. Google Maven and Maven Central provide the dependencies declared in the Gradle files. The application and debug-test classpaths use the [Gradle lockfile](../../mobile-controller/android/app/gradle.lockfile).

From the checkout root:

```powershell
$env:BUTTONPOINT_PYTHON = (Get-Command python.exe -CommandType Application).Source
Set-Location mobile-controller/android
.\gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:compileDebugKotlin :app:assembleDebug
```

Set `BUTTONPOINT_PYTHON` to a Python 3.12 executable if it is unavailable on PATH. Existing setups can still use `CLICKPILOT_PYTHON`. Find unit-test XML in `app/build/test-results/testDebugUnitTest`, lint reports in `app/build/reports`, and the debug APK and package/version metadata in `app/build/outputs/apk/debug`. The ordinary debug package is `com.clickpilot.mobile.debug`. Debug signing is for local development. The production application ID remains `com.clickpilot.mobile`.

## Plugins, docs and distribution evidence

From the checkout root with Node.js and Python:

```powershell
node plugins/MoteDeck2Vokie/tests/private-worker.test.mjs
node --test plugins/WeTypeAutoContinuation/test_browser_receipt.js
python tools/check_doc_links.py
python tools/check_public_source.py
```

The development tests can run while editing source. The Windows candidate entry and Android APK packaging require the distribution evidence committed with the reviewed snapshot. A changed or missing file invalidates that evidence. Maintainers issue updated evidence after reviewing the affected source and assets. See [asset licenses](../../ASSET_LICENSES.md) and [third-party notices](../../THIRD_PARTY_NOTICES.md).
