import XCTest
@testable import ButtonPointProtocol

final class VoiceStreamerV2Tests: XCTestCase {
    func testFixedPCMStreamingV2LedgerWithShortTailFrame() throws {
        let streamer = VoiceStreamerV2(session: "sess-ios-1", startingSeq: 10)
        let start = try streamer.beginRequest(requestId: "req-v2-1")
        XCTAssertEqual(start.mode, "streaming_v2")
        XCTAssertEqual(start.seq, 10)

        // Audio must be rejected before voice_ready
        let pcm = Data(repeating: 0x2A, count: 640 * 2 + 160) // 2 full frames + 80-sample short tail
        XCTAssertThrowsError(try streamer.streamFixedPCM(requestId: "req-v2-1", pcm16LE: pcm))

        try streamer.confirmVoiceReady(requestId: "req-v2-1", mode: "streaming_v2")
        let result = try streamer.streamFixedPCM(requestId: "req-v2-1", pcm16LE: pcm)

        XCTAssertEqual(result.dataMessages.count, 3)
        XCTAssertEqual(result.dataMessages[0].frame_seq, 0)
        XCTAssertEqual(result.dataMessages[0].sample_count, 320)
        XCTAssertEqual(result.dataMessages[2].frame_seq, 2)
        XCTAssertEqual(result.dataMessages[2].sample_offset, 640)
        XCTAssertEqual(result.dataMessages[2].sample_count, 80)

        XCTAssertEqual(result.endMessage.frame_count, 3)
        XCTAssertEqual(result.endMessage.total_samples, 720)
        XCTAssertEqual(result.endMessage.source_cutoff_samples, 720)
        XCTAssertEqual(result.endMessage.pcm_sha256, VoiceStreamerV2.sha256Hex(pcm))
        XCTAssertEqual(result.endMessage.pcm_sha256.count, 64)
    }

    func testCancelImmediatelyClearsActiveState() throws {
        let streamer = VoiceStreamerV2(session: "sess-ios-2")
        _ = try streamer.beginRequest(requestId: "req-cancel")
        try streamer.confirmVoiceReady(requestId: "req-cancel", mode: "streaming_v2")
        let cancel = streamer.cancel(requestId: "req-cancel")
        XCTAssertEqual(cancel.type, "voice_cancel")
        XCTAssertEqual(streamer.state, .cancelled(requestId: "req-cancel"))
    }
}
