import SwiftUI
import ButtonPointProtocol

public enum ButtonPointTab: String, CaseIterable, Identifiable, Sendable {
    case dpad
    case touchpad
    case keys
    case devices

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .dpad: return "D-Pad"
        case .touchpad: return "Touchpad"
        case .keys: return "Keys"
        case .devices: return "Devices"
        }
    }

    public var systemImage: String {
        switch self {
        case .dpad: return "dpad"
        case .touchpad: return "rectangle.and.hand.point.up.left"
        case .keys: return "keyboard"
        case .devices: return "laptopcomputer.and.iphone"
        }
    }

    public var accessibilityId: String {
        "bp.dock.\(rawValue)"
    }
}

@MainActor
public final class ButtonPointAppModel: ObservableObject {
    @Published public var activeTab: ButtonPointTab = .dpad
    @Published public var pairing = PairingStateMachine()
    @Published public var discoveredHosts: [DiscoveredBonjourHost] = []
    @Published public var skinBundle: IOSSkinBundle = .defaultBundle
    @Published public var previewDarkMode: Bool = false
    @Published public var lastActionStatus: String = "Idle"
    @Published public var voiceReady: Bool = false

    public init() {}

    public func emergencyStop() {
        pairing.emergencyStop()
        voiceReady = false
        lastActionStatus = "Stopped"
    }

    public func handleScenePhase(_ phase: ScenePhase) {
        if phase != .active {
            pairing.stopOnBackgroundOrLock()
            voiceReady = false
        }
    }

    public func sendMove(dx: Int, dy: Int) {
        let clampedX = max(-WireConstants.maxMoveDelta, min(WireConstants.maxMoveDelta, dx))
        let clampedY = max(-WireConstants.maxMoveDelta, min(WireConstants.maxMoveDelta, dy))
        lastActionStatus = "Move (\(clampedX), \(clampedY))"
    }

    public func sendScroll(dx: Int, dy: Int) {
        let clampedX = max(-WireConstants.maxScrollDelta, min(WireConstants.maxScrollDelta, dx))
        let clampedY = max(-WireConstants.maxScrollDelta, min(WireConstants.maxScrollDelta, dy))
        lastActionStatus = "Scroll (\(clampedX), \(clampedY))"
    }

    public func triggerAction(_ actionId: String) {
        lastActionStatus = "Action: \(actionId)"
    }
}
