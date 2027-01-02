# ButtonPoint iOS Controller (Phase 0 Skeleton)

Swift Package containing the shared `ButtonPointProtocol` core (v1/v2 framing,
bounds enforcement, LAN TLS certificate fingerprint pinning) and the minimal
`ButtonPointApp` SwiftUI shell.

## Cloud-only development mode (no Apple Developer account)

Runs natively on GitHub Actions Apple Silicon (`xcode-27`) via
`.github/workflows/ios-ci.yml`:

```bash
cd mobile-controller/ios
swift test
```

Code signing and TestFlight export are deferred to Phase 3 once an Apple
Developer account is configured.
