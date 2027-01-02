import Foundation
#if canImport(CryptoKit)
import CryptoKit
#endif

public enum VoiceStreamerError: Error, Equatable {
    case notReadyForAudio
    case requestAlreadyActive(String)
    case requestMismatch(expected: String, got: String)
    case unsupportedMode(String)
    case emptyAudioSource
}

public enum VoiceStreamState: Equatable, Sendable {
    case idle
    case awaitingReady(requestId: String)
    case streaming(requestId: String)
    case completed(requestId: String)
    case cancelled(requestId: String)
}

public struct VoiceStartMessage: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let session: String
    public let seq: Int
    public let request: String
    public let mode: String

    public init(session: String, seq: Int, request: String, mode: String = "streaming_v2") {
        self.v = WireConstants.version
        self.type = "voice_start"
        self.session = session
        self.seq = seq
        self.request = request
        self.mode = mode
    }
}

public struct VoiceDataMessage: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let session: String
    public let seq: Int
    public let request: String
    public let frame_seq: Int
    public let sample_offset: Int
    public let sample_count: Int
    public let pcm: String
}

public struct VoiceEndMessage: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let session: String
    public let seq: Int
    public let request: String
    public let frame_count: Int
    public let total_samples: Int
    public let source_cutoff_samples: Int
    public let pcm_sha256: String
}

public struct VoiceCancelMessage: Codable, Equatable, Sendable {
    public let v: Int
    public let type: String
    public let session: String
    public let seq: Int
    public let request: String
}

public struct FixedPCMStreamResult: Equatable, Sendable {
    public let dataMessages: [VoiceDataMessage]
    public let endMessage: VoiceEndMessage
}

public final class VoiceStreamerV2 {
    public static let standardFrameBytes: Int = 640 // 320 samples @ 16 kHz mono PCM16 LE (20 ms)

    public private(set) var state: VoiceStreamState = .idle
    private var nextSeq: Int
    private let session: String

    public init(session: String, startingSeq: Int = 1) {
        self.session = session
        self.nextSeq = startingSeq
    }

    public func beginRequest(requestId: String) throws -> VoiceStartMessage {
        switch state {
        case .awaitingReady(let active), .streaming(let active):
            throw VoiceStreamerError.requestAlreadyActive(active)
        case .idle, .completed, .cancelled:
            break
        }
        state = .awaitingReady(requestId: requestId)
        defer { nextSeq += 1 }
        return VoiceStartMessage(session: session, seq: nextSeq, request: requestId, mode: "streaming_v2")
    }

    public func confirmVoiceReady(requestId: String, mode: String) throws {
        guard case .awaitingReady(let expected) = state else {
            throw VoiceStreamerError.notReadyForAudio
        }
        guard expected == requestId else {
            throw VoiceStreamerError.requestMismatch(expected: expected, got: requestId)
        }
        guard mode == "streaming_v2" else {
            throw VoiceStreamerError.unsupportedMode(mode)
        }
        state = .streaming(requestId: requestId)
    }

    /// Stream a fixed 16 kHz mono PCM16 LE fixture (supports cloud CI without mic hardware).
    public func streamFixedPCM(requestId: String, pcm16LE: Data) throws -> FixedPCMStreamResult {
        guard case .streaming(let expected) = state else {
            throw VoiceStreamerError.notReadyForAudio
        }
        guard expected == requestId else {
            throw VoiceStreamerError.requestMismatch(expected: expected, got: requestId)
        }
        guard !pcm16LE.isEmpty, pcm16LE.count % 2 == 0 else {
            throw VoiceStreamerError.emptyAudioSource
        }

        var frames: [VoiceDataMessage] = []
        var frameSeq = 0
        var sampleOffset = 0
        var byteOffset = 0

        while byteOffset < pcm16LE.count {
            let end = min(byteOffset + Self.standardFrameBytes, pcm16LE.count)
            let slice = Data(pcm16LE[byteOffset..<end])
            let sampleCount = try WireFramer.validatePCMFrame(slice)
            let msg = VoiceDataMessage(
                v: WireConstants.version,
                type: "voice_data",
                session: session,
                seq: nextSeq,
                request: requestId,
                frame_seq: frameSeq,
                sample_offset: sampleOffset,
                sample_count: sampleCount,
                pcm: slice.base64EncodedString()
            )
            nextSeq += 1
            frames.append(msg)
            frameSeq += 1
            sampleOffset += sampleCount
            byteOffset = end
        }

        let digestHex = Self.sha256Hex(pcm16LE)
        let endMsg = VoiceEndMessage(
            v: WireConstants.version,
            type: "voice_end",
            session: session,
            seq: nextSeq,
            request: requestId,
            frame_count: frames.count,
            total_samples: sampleOffset,
            source_cutoff_samples: sampleOffset,
            pcm_sha256: digestHex
        )
        nextSeq += 1
        state = .completed(requestId: requestId)
        return FixedPCMStreamResult(dataMessages: frames, endMessage: endMsg)
    }

    public func cancel(requestId: String) -> VoiceCancelMessage {
        state = .cancelled(requestId: requestId)
        defer { nextSeq += 1 }
        return VoiceCancelMessage(
            v: WireConstants.version,
            type: "voice_cancel",
            session: session,
            seq: nextSeq,
            request: requestId
        )
    }

    public static func sha256Hex(_ data: Data) -> String {
        #if canImport(CryptoKit)
        return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        #else
        return String(repeating: "0", count: 64)
        #endif
    }
}
