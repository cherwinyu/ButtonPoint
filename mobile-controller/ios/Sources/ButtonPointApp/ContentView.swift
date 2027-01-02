import SwiftUI
import ButtonPointProtocol

public struct ButtonPointRootView: View {
    @StateObject private var model = ButtonPointAppModel()
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    public init() {}

    private var isMaxAccessibilityTier: Bool {
        dynamicTypeSize >= .accessibility4
    }

    public var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider()
            Group {
                switch model.activeTab {
                case .dpad:
                    DPadView(model: model)
                case .touchpad:
                    TouchpadView(model: model)
                case .keys:
                    KeysView(model: model)
                case .devices:
                    DevicesView(model: model)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            Divider()
            dockBar
        }
        .preferredColorScheme(model.previewDarkMode ? .dark : nil)
        .onChange(of: scenePhase) { newPhase in
            model.handleScenePhase(newPhase)
        }
    }

    private var headerBar: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("ButtonPoint")
                    .font(.headline)
                Text(model.pairing.state.rawValue)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .accessibilityIdentifier("bp.header.status")

            Spacer(minLength: 8)

            Button(role: .destructive) {
                model.emergencyStop()
            } label: {
                Text("Stop")
                    .fontWeight(.semibold)
                    .padding(.horizontal, isMaxAccessibilityTier ? 10 : 14)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.borderedProminent)
            .accessibilityIdentifier("bp.header.stop")
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    private var dockBar: some View {
        HStack(spacing: 0) {
            ForEach(ButtonPointTab.allCases) { tab in
                Button {
                    model.activeTab = tab
                } label: {
                    VStack(spacing: 4) {
                        Image(systemName: tab.systemImage)
                            .font(.system(size: 20))
                        if !isMaxAccessibilityTier {
                            Text(tab.title)
                                .font(.caption2)
                                .lineLimit(1)
                        }
                    }
                    .frame(maxWidth: .infinity, minHeight: 56)
                    .foregroundStyle(model.activeTab == tab ? Color.accentColor : Color.secondary)
                }
                .accessibilityIdentifier(tab.accessibilityId)
            }
        }
        .padding(.horizontal, 8)
        .padding(.bottom, 8)
    }
}
