# ButtonPoint architecture overview

ButtonPoint consists of a settings interface, remote runtime service, platform backends, and optional plugins. The [program entry point](../../apps/windows/rc003/src/motedeck/__main__.py) selects the launch path; the [application layer](../../apps/windows/rc003/src/motedeck/app.py) assembles the runtime. See the [private runtime guide](../guides/private-mouse-control.md) for ownership of private Windows configuration and system tasks.

- After selecting a device, [devices and connections](modules/devices.md) obtain keys and audio through platform backends.
- [Button routing](modules/buttons.md) triggers actions according to gestures and current configuration. Direction keys can also be handled by the [pointer or navigation module](modules/mouse-navigation.md).
- [Recording and output](modules/audio.md) handle device audio. The [voice-host module](modules/voice-hosts.md) coordinates input methods, voice hotkeys, and playback recovery. [Plugins](modules/integrations.md) add host-specific features.
- The [settings and desktop module](modules/desktop.md) manages configuration and UI; the [diagnostics module](modules/diagnostics.md) provides runtime evidence. [Linux](modules/linux.md) uses separate experimental platform backends.
- [Appearance and skins](modules/skins.md) cover the Windows and Android skin contract. The [Android phone controller](modules/mobile-controller.md) shares the action catalog with Windows over RFCOMM. [Packaging, licenses, and privacy](modules/packaging.md) and [versioning and test orchestration](modules/versioning.md) have their own module pages.

For detailed material from upstream imports, see the [historical Windows architecture ledger](../../apps/windows/rc003/WINDOWS-ARCHITECTURE-LEDGER.md). Follow feature modules back to the code when determining current behavior.
