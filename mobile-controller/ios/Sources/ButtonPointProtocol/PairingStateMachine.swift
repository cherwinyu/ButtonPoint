import Foundation

public enum PairingState: String, CaseIterable, Equatable, Sendable {
    case idle = "Idle"
    case localNetworkPrePrompt = "LocalNetworkPrePrompt"
    case scanningBonjour = "ScanningBonjour"
    case bonjourListReady = "BonjourListReady"
    case localNetworkDenied = "LocalNetworkDenied"
    case scanEmptyFallback = "ScanEmptyFallback"
    case pairingCodeEntry = "PairingCodeEntry"
    case qrScanning = "QrScanning"
    case manualInput = "ManualInput"
    case verifyingFingerprint = "VerifyingFingerprint"
    case awaitingHostApproval = "AwaitingHostApproval"
    case connectedReady = "ConnectedReady"
    case pairingFailed = "PairingFailed"
}

public enum PairingEvent: String, Equatable, Sendable {
    case tapAddComputerFirstTime = "tap_add_computer_first_time"
    case tapStartScan = "tap_start_scan"
    case bonjourHostFound = "bonjour_host_found"
    case localNetworkDenied = "local_network_denied"
    case scanTimeout5s = "scan_timeout_5s"
    case selectHost = "select_host"
    case tapQrScan = "tap_qr_scan"
    case tapManualInput = "tap_manual_input"
    case submitPairingCode = "submit_pairing_code"
    case qrPayloadParsed = "qr_payload_parsed"
    case submitManualHost = "submit_manual_host"
    case confirmFingerprint = "confirm_fingerprint"
    case fingerprintMismatch = "fingerprint_mismatch"
    case hostReady = "host_ready"
    case hostDeniedOrExpired = "host_denied_or_expired"
}

public enum PairingError: Error, Equatable {
    case invalidTransition(from: PairingState, event: PairingEvent)
    case invalidPairingCode(String)
    case invalidHostEndpoint(String)
    case invalidQRPayload
}

public struct InvitationQRPayload: Codable, Equatable, Sendable {
    public let v: Int
    public let transport: String
    public let host: String
    public let port: Int
    public let host_cert_sha256: String
    public let nonce: String

    public static func parse(from jsonString: String) throws -> InvitationQRPayload {
        guard let data = jsonString.data(using: .utf8) else {
            throw PairingError.invalidQRPayload
        }
        let payload = try JSONDecoder().decode(InvitationQRPayload.self, from: data)
        guard payload.v == WireConstants.version,
              payload.transport == "lan_tls",
              !payload.host.isEmpty,
              (1...65535).contains(payload.port),
              !payload.nonce.isEmpty else {
            throw PairingError.invalidQRPayload
        }
        _ = try TLSIdentityPin(payload.host_cert_sha256)
        return payload
    }
}

public struct PairingStateMachine: Equatable, Sendable {
    public private(set) var state: PairingState = .idle
    public private(set) var pendingHost: String?
    public private(set) var pendingPort: Int?
    public private(set) var pendingHostPin: TLSIdentityPin?
    public private(set) var retryStoppedForBackground: Bool = false

    public init(initialState: PairingState = .idle) {
        self.state = initialState
    }

    public static func validatePairingCode(_ code: String) throws -> String {
        guard code.count == 6, code.allSatisfy({ ("0"..."9").contains($0) }) else {
            throw PairingError.invalidPairingCode(code)
        }
        return code
    }

    public static func validateManualHost(_ host: String, port: Int) throws -> (String, Int) {
        let trimmed = host.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, (1...65535).contains(port) else {
            throw PairingError.invalidHostEndpoint("\(host):\(port)")
        }
        return (trimmed, port)
    }

    @discardableResult
    public mutating func apply(_ event: PairingEvent) throws -> PairingState {
        let next: PairingState?
        switch (state, event) {
        case (.idle, .tapAddComputerFirstTime):
            next = .localNetworkPrePrompt
        case (.localNetworkPrePrompt, .tapStartScan):
            next = .scanningBonjour
        case (.scanningBonjour, .bonjourHostFound):
            next = .bonjourListReady
        case (.scanningBonjour, .localNetworkDenied):
            next = .localNetworkDenied
        case (.scanningBonjour, .scanTimeout5s):
            next = .scanEmptyFallback
        case (.bonjourListReady, .selectHost):
            next = .pairingCodeEntry
        case (.localNetworkDenied, .tapQrScan), (.scanEmptyFallback, .tapQrScan):
            next = .qrScanning
        case (.localNetworkDenied, .tapManualInput), (.scanEmptyFallback, .tapManualInput):
            next = .manualInput
        case (.pairingCodeEntry, .submitPairingCode):
            next = .verifyingFingerprint
        case (.qrScanning, .qrPayloadParsed):
            next = .verifyingFingerprint
        case (.manualInput, .submitManualHost):
            next = .verifyingFingerprint
        case (.verifyingFingerprint, .confirmFingerprint):
            next = .awaitingHostApproval
        case (.verifyingFingerprint, .fingerprintMismatch):
            next = .pairingFailed
        case (.awaitingHostApproval, .hostReady):
            next = .connectedReady
        case (.awaitingHostApproval, .hostDeniedOrExpired):
            next = .pairingFailed
        default:
            next = nil
        }

        guard let target = next else {
            throw PairingError.invalidTransition(from: state, event: event)
        }
        state = target
        retryStoppedForBackground = false
        return target
    }

    public mutating func loadQRPayload(_ json: String) throws -> InvitationQRPayload {
        let parsed = try InvitationQRPayload.parse(from: json)
        pendingHost = parsed.host
        pendingPort = parsed.port
        pendingHostPin = try TLSIdentityPin(parsed.host_cert_sha256)
        _ = try apply(.qrPayloadParsed)
        return parsed
    }

    public mutating func stopOnBackgroundOrLock() {
        retryStoppedForBackground = true
        if state != .connectedReady {
            state = .idle
        }
    }

    public mutating func emergencyStop() {
        pendingHost = nil
        pendingPort = nil
        pendingHostPin = nil
        retryStoppedForBackground = true
        state = .idle
    }
}
