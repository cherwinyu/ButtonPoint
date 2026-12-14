# Windows verification

Use [the development build guide](../../../docs/development/public-build.md) for the Windows candidate and [the validation guide](VALIDATION-AND-DELIVERY.md) for focused changes.

Run automated tests with an isolated configuration and live injection disabled. Check the complete process output through interpreter shutdown. Record the source SHA, toolchain, working directory, counts, skips and exit code. Keep raw output private and share redacted excerpts.

## Normal UI and hardware checks

| Area | What to observe |
|---|---|
| Settings and connection | First startup, locale, scaling, pair and reconnect on supported remotes. Check connected status separately from button delivery. |
| Keyboard and pointer | Verify press and release, relative movement, scrolling, remapping and button recovery after focus or connection changes. |
| Android control | Pair, authorize, switch between targets, decline, stop and recover. Check the active controller after each decision. |
| Voice | Observe capture start and cutoff, transport, host key release, and insertion into the original edit box separately. Verify cancellation at each boundary. |
| Installation | On a separate approved machine, verify first install, same-identity upgrade, rollback and configuration retention. |

Current Windows hardware coverage and external WeType completion still require live validation. In particular, outgoing audio and released hotkeys do not confirm that the IME committed or discarded the segment. See [Android control](../../../docs/guides/android-bluetooth-control.md) and [WeType meeting audio troubleshooting](../../../docs/guides/wetype-wecom-audio-troubleshooting.md).
