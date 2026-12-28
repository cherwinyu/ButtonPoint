import SwiftUI
import ButtonPointProtocol

public struct ButtonPointRootView: View {
    @State private var isConnected = false

    public init() {}

    public var body: some View {
        VStack(spacing: 16) {
            Text("ButtonPoint")
                .font(.title2.bold())
            Text(isConnected ? "Connected (LAN TLS)" : "Ready to discover \(WireConstants.bonjourServiceType)")
                .font(.subheadline)
                .foregroundStyle(.secondary)
            Button(role: .destructive) {
                isConnected = false
            } label: {
                Text("Stop")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
        }
        .padding()
    }
}
