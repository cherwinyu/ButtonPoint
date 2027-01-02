import SwiftUI
import ButtonPointProtocol

public struct DevicesView: View {
    @ObservedObject var model: ButtonPointAppModel
    @State private var manualHost: String = ""
    @State private var manualPort: String = "58421"
    @State private var pairingCode: String = ""

    public var body: some View {
        Form {
            Section("LAN TLS + Bonjour Discovery") {
                Text("State: \(model.pairing.state.rawValue)")
                    .font(.subheadline)

                Button("Scan Nearby Computers") {
                    if model.pairing.state == .idle {
                        _ = try? model.pairing.apply(.tapAddComputerFirstTime)
                    }
                    if model.pairing.state == .localNetworkPrePrompt {
                        _ = try? model.pairing.apply(.tapStartScan)
                    }
                }
                .accessibilityIdentifier("bp.devices.scan")

                Button("Pair via QR Code") {
                    _ = try? model.pairing.apply(.tapQrScan)
                }
                .accessibilityIdentifier("bp.devices.qr")

                Button("Manual Host & Port") {
                    _ = try? model.pairing.apply(.tapManualInput)
                }
                .accessibilityIdentifier("bp.devices.manual")
            }

            Section("Manual Fallback") {
                TextField("Host IP (e.g. 192.168.1.10)", text: $manualHost)
                TextField("Port", text: $manualPort)
                TextField("6-Digit Pairing Code", text: $pairingCode)
            }

            Section("Skin Preview (\(model.skinBundle.skinId))") {
                Toggle("Preview Dark Mode", isOn: $model.previewDarkMode)
                    .accessibilityIdentifier("bp.devices.skin_preview")
                Text("Fingerprint: \(model.skinBundle.visualFingerprint)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }
}
