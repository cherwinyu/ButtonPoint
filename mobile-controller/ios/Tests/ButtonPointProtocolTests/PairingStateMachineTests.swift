import XCTest
@testable import ButtonPointProtocol

final class PairingStateMachineTests: XCTestCase {
    func testBonjourHappyPathToConnectedReady() throws {
        var sm = PairingStateMachine()
        XCTAssertEqual(sm.state, .idle)
        XCTAssertEqual(try sm.apply(.tapAddComputerFirstTime), .localNetworkPrePrompt)
        XCTAssertEqual(try sm.apply(.tapStartScan), .scanningBonjour)
        XCTAssertEqual(try sm.apply(.bonjourHostFound), .bonjourListReady)
        XCTAssertEqual(try sm.apply(.selectHost), .pairingCodeEntry)
        XCTAssertEqual(try sm.apply(.submitPairingCode), .verifyingFingerprint)
        XCTAssertEqual(try sm.apply(.confirmFingerprint), .awaitingHostApproval)
        XCTAssertEqual(try sm.apply(.hostReady), .connectedReady)
    }

    func testLocalNetworkDeniedFallbackToQRAndFingerprintMismatch() throws {
        var sm = PairingStateMachine()
        _ = try sm.apply(.tapAddComputerFirstTime)
        _ = try sm.apply(.tapStartScan)
        XCTAssertEqual(try sm.apply(.localNetworkDenied), .localNetworkDenied)
        XCTAssertEqual(try sm.apply(.tapQrScan), .qrScanning)

        let validPin = "tls-sha256:" + String(repeating: "a1", count: 32)
        let qr = #"{"v":1,"transport":"lan_tls","host":"192.168.1.42","port":58421,"host_cert_sha256":"\#(validPin)","nonce":"deadbeef"}"#
        let parsed = try sm.loadQRPayload(qr)
        XCTAssertEqual(parsed.host, "192.168.1.42")
        XCTAssertEqual(sm.state, .verifyingFingerprint)
        XCTAssertEqual(sm.pendingHostPin?.rawValue, validPin)

        XCTAssertEqual(try sm.apply(.fingerprintMismatch), .pairingFailed)
    }

    func testScanEmptyManualFallbackAndBackgroundStop() throws {
        var sm = PairingStateMachine()
        _ = try sm.apply(.tapAddComputerFirstTime)
        _ = try sm.apply(.tapStartScan)
        XCTAssertEqual(try sm.apply(.scanTimeout5s), .scanEmptyFallback)
        XCTAssertEqual(try sm.apply(.tapManualInput), .manualInput)
        _ = try PairingStateMachine.validateManualHost("192.168.1.9", port: 58421)
        _ = try PairingStateMachine.validatePairingCode("123456")

        sm.stopOnBackgroundOrLock()
        XCTAssertTrue(sm.retryStoppedForBackground)
        XCTAssertEqual(sm.state, .idle)
    }

    func testInvalidTransitionAndPairingCodeRejected() {
        var sm = PairingStateMachine()
        XCTAssertThrowsError(try sm.apply(.hostReady))
        XCTAssertThrowsError(try PairingStateMachine.validatePairingCode("12ab56"))
        XCTAssertThrowsError(try PairingStateMachine.validateManualHost("", port: 58421))
    }
}
