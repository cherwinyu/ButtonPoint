import Foundation

public enum WireProtocolError: Error, Equatable {
    case invalidLength(Int)
    case invalidUTF8
    case invalidJSON
    case unsupportedVersion(Int)
    case deltaOutOfBounds(Int, Int)
    case invalidTLSPin(String)
    case invalidPCMFrameLength(Int)
}

public enum WireConstants {
    public static let version: Int = 1
    public static let minPayloadBytes: Int = 2
    public static let maxPayloadBytes: Int = 8192
    public static let maxMoveDelta: Int = 128
    public static let maxScrollDelta: Int = 8
    public static let maxPCMFrameBytes: Int = 1920
    public static let bonjourServiceType: String = "_buttonpoint._tcp"
    public static let receiveLeaseSeconds: TimeInterval = 1.65
}

public struct TLSIdentityPin: Equatable, Hashable, Sendable {
    public let rawValue: String

    public init(_ rawValue: String) throws {
        let prefix = "tls-sha256:"
        guard rawValue.hasPrefix(prefix) else {
            throw WireProtocolError.invalidTLSPin(rawValue)
        }
        let hex = rawValue.dropFirst(prefix.count)
        guard hex.count == 64, hex.allSatisfy({ ("0"..."9").contains($0) || ("a"..."f").contains($0) }) else {
            throw WireProtocolError.invalidTLSPin(rawValue)
        }
        self.rawValue = rawValue
    }
}

public struct HelloMessage: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let resume_token: String?

    public init(resumeToken: String? = nil) {
        self.v = WireConstants.version
        self.type = "hello"
        self.resume_token = resumeToken
    }
}

public struct MoveMessage: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let session: String
    public let seq: Int
    public let dx: Int
    public let dy: Int

    public init(session: String, seq: Int, dx: Int, dy: Int) throws {
        guard abs(dx) <= WireConstants.maxMoveDelta, abs(dy) <= WireConstants.maxMoveDelta else {
            throw WireProtocolError.deltaOutOfBounds(dx, dy)
        }
        self.v = WireConstants.version
        self.type = "move"
        self.session = session
        self.seq = seq
        self.dx = dx
        self.dy = dy
    }
}

public struct ScrollMessage: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let session: String
    public let seq: Int
    public let dx: Int
    public let dy: Int

    public init(session: String, seq: Int, dx: Int, dy: Int) throws {
        guard abs(dx) <= WireConstants.maxScrollDelta, abs(dy) <= WireConstants.maxScrollDelta else {
            throw WireProtocolError.deltaOutOfBounds(dx, dy)
        }
        self.v = WireConstants.version
        self.type = "scroll"
        self.session = session
        self.seq = seq
        self.dx = dx
        self.dy = dy
    }
}

public enum WireFramer {
    public static func encode<T: Encodable>(_ message: T) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let payload = try encoder.encode(message)
        guard payload.count >= WireConstants.minPayloadBytes,
              payload.count <= WireConstants.maxPayloadBytes else {
            throw WireProtocolError.invalidLength(payload.count)
        }
        var length = UInt32(payload.count).bigEndian
        var frame = Data(bytes: &length, count: 4)
        frame.append(payload)
        return frame
    }

    public static func validatePCMFrame(_ pcm16LE: Data) throws -> Int {
        let count = pcm16LE.count
        guard count >= 2, count <= WireConstants.maxPCMFrameBytes, count % 2 == 0 else {
            throw WireProtocolError.invalidPCMFrameLength(count)
        }
        return count / 2
    }
}

public final class WireFrameDecoder {
    private var buffer = Data()

    public init() {}

    public func append(_ chunk: Data) throws -> [Data] {
        buffer.append(chunk)
        var payloads: [Data] = []

        while buffer.count >= 4 {
            let length = buffer.prefix(4).reduce(UInt32(0)) { ($0 << 8) | UInt32($1) }
            let size = Int(length)
            guard size >= WireConstants.minPayloadBytes,
                  size <= WireConstants.maxPayloadBytes else {
                buffer.removeAll(keepingCapacity: false)
                throw WireProtocolError.invalidLength(size)
            }
            guard buffer.count >= 4 + size else {
                break
            }
            let payload = Data(buffer[4..<(4 + size)])
            buffer.removeFirst(4 + size)
            payloads.append(payload)
        }

        return payloads
    }
}

public protocol MobileTransport: AnyObject {
    var peerPin: TLSIdentityPin { get }
    func send(_ frame: Data) throws
    func close()
}
