# ButtonPoint Mobile Android test build

Using JDK 17, Android SDK Platform 35, and Build Tools 35.0.0, run the following in this directory with the repository's Gradle Wrapper:

```powershell
.\gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleDebug
```

On Linux you can run `bash ./gradlew` with the same tasks. Set `ANDROID_HOME`, or point to the SDK in a local `local.properties` file. The output is `app/build/outputs/apk/debug/app-debug.apk`, signed with the local Android debug certificate. Over-install requires the same signature. Minimum Android 8 (API 26), target API 35.

Android and Windows share the [action catalog](../../apps/windows/rc003/src/motedeck/mobile_controller/shared/action_catalog/actions.json). The [connection and acceptance guide](../../docs/guides/android-bluetooth-control.md) covers first-time authorization, the first Enter, the supported scope, and known limits.

For home-screen interaction, see the [D-pad, center pointing stick, and global voice implementation plan](../docs/pointing-stick.md), including case-study source links, reuse inventory, gesture demo, and phased acceptance criteria.

See Bluetooth input latency measurements for the Redmi and Windows transport comparison and the adapter isolation procedure.
