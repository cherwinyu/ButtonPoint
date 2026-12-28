import XCTest
@testable import ButtonPointProtocol

final class WireProtocolTests: XCTestCase {
    func testHelloRoundTripAcrossPartialChunks() throws {
        let hello = HelloMessage()
        let frame = try WireFramer.encode(hello)
        XCTAssertGreaterThan(frame.count, 4)

        let decoder = WireFrameDecoder()
        var decodedPayloads: [Data] = []
        for index in stride(from: 0, to: frame.count, by: 3) {
            let end = min(index + 3, frame.count)
            let chunk = Data(frame[index..<end])
            decodedPayloads.append(contentsOf: try decoder.append(chunk))
        }

        XCTAssertEqual(decodedPayloads.count, 1)
        let decoded = try JSONDecoder().decode(HelloMessage.self, from: decodedPayloads[0])
        XCTAssertEqual(decoded, hello)
    }

    func testOversizedFrameRejectedFailClosed() {
        var header = UInt32(WireConstants.maxPayloadBytes + 1).bigEndian
        let data = Data(bytes: &header, count: 4)
        let decoder = WireFrameDecoder()
        XCTAssertThrowsError(try decoder.append(data)) { error in
            XCTAssertEqual(error as? WireProtocolError, .invalidLength(WireConstants.maxPayloadBytes + 1))
        }
    }

    func testMoveAndScrollBoundsFailClosed() throws {
        _ = try MoveMessage(session: "s1", seq: 1, dx: 128, dy: -128)
        XCTAssertThrowsError(try MoveMessage(session: "s1", seq: 2, dx: 129, dy: 0))

        _ = try ScrollMessage(session: "s1", seq: 3, dx: 8, dy: -8)
        XCTAssertThrowsError(try ScrollMessage(session: "s1", seq: 4, dx: 0, dy: -9))
    }

    func testTLSIdentityPinValidation() throws {
        let valid = "tls-sha256:" + String(repeating: "ab", count: 32)
        let pin = try TLSIdentityPin(valid)
        XCTAssertEqual(pin.rawValue, valid)

        XCTAssertThrowsError(try TLSIdentityPin("tls-sha256:short"))
        XCTAssertThrowsError(try TLSIdentityPin("tls-sha256:" + String(repeating: "AB", count: 32)))
    }

    func testPCMFrameValidation() throws {
        let frame = Data(repeating: 0x01, count: 640)
        XCTAssertEqual(try WireFramer.validatePCMFrame(frame), 320)
        XCTAssertThrowsError(try WireFramer.validatePCMFrame(Data([0x01, 0x02, 0x03])))
        XCTAssertThrowsError(try WireFramer.validatePCMFrame(Data(repeating: 0, count: 1922)))
    }
}
