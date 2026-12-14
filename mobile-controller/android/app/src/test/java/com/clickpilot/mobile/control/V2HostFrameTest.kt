package com.clickpilot.mobile.control

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayInputStream
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException

class V2HostFrameTest {
    private val session = "1".repeat(32)

    @Test fun validWhitespaceAndMemberOrder() {
        val frame = V2HostFrame.decode(" {  \"seq\": 1,\n\"session\":\"$session\", \"type\": \"pong\", \"v\":2 }\r\n")
        frame.established(session, 1)
        assertEquals("pong", frame.type)
    }

    @Test fun strictEnvelopeAndSequence() {
        val packet = """{"v":2,"type":"pong","session":"$session","seq":1}"""
        val invalid = listOf(
            packet.replace("\"session\":\"$session\"", "\"unused\":true"),
            packet.replace(",\"seq\":1", ""),
            packet.replace(""""seq":1""", """"seq":null"""),
            packet.replace(""""seq":1""", """"seq":"1""""),
            packet.replace(""""seq":1""", """"seq":1.0"""),
            packet.replace(""""seq":1""", """"seq":2"""),
            packet.replace(""""seq":1""", """"seq":0"""),
            packet.replace(session, "2".repeat(32)),
            packet.replace(""""v":2""", """"v":1"""),
            packet.replace(""""v":2""", """"v":true"""),
            packet.replace(""""type":"pong"""", """"type":null"""),
        )
        invalid.forEach { json ->
            assertThrows(json, Exception::class.java) { V2HostFrame.decode(json).established(session, 1) }
        }
        assertThrows(Exception::class.java) { V2HostFrame.decode(packet).established(session, 2) }
    }

    @Test fun strictSyntaxAndUtf8() {
        val malformed = listOf(
            """{"v":2,"type":"pong","type":"ping"}""",
            """{"v":2,"type":"pong","x":{"k":1,"\u006b":2}}""",
            """{"v":2,"type":"pong",}""",
            """{"v":2,"type":"pong","x":[null,]}""",
            """{"v":2,"type":"pong","x":01}""",
            """{"v":2,"type":"pong","x":NaN}""",
            """{"v":2,"type":"pong","x":"\q"}""",
            "{\"v\":2,\"type\":\"po\nng\"}",
            """{"v":2,"type":"pong"}{}""",
            """[{"v":2,"type":"pong"}]""",
            """{"v":2,"type":"pong"""",
            "{\"v\":2,\"type\":\"pong\",\"x\":\"" + "a".repeat(8192) + "\"}",
        )
        malformed.forEach { json ->
            assertThrows(json.take(120), Exception::class.java) { V2HostFrame.decode(json) }
        }
        assertThrows(CharacterCodingException::class.java) {
            V2HostFrame.decodeUtf8(byteArrayOf(0xc3.toByte(), 0x28))
        }
    }

    @Test fun productionReaderRejectsTruncatedOversizedAndInvalidUtf8Frames() {
        val reader = V2ControlSession()
        val invalid = listOf(
            byteArrayOf(0, 0, 0),
            ByteBuffer.allocate(7).putInt(4).put(byteArrayOf(1, 2, 3)).array(),
            ByteBuffer.allocate(4).putInt(8193).array(),
            ByteBuffer.allocate(6).putInt(2).put(0xc3.toByte()).put(0x28.toByte()).array(),
        )
        invalid.forEach { bytes ->
            assertThrows(Exception::class.java) { reader.readFrame(ByteArrayInputStream(bytes)) }
        }
    }

    @Test fun profileReceiptsRejectWrongTypesAndDecodeAnAuthoritativeConflict() {
        val prefix = """"v":2,"session":"$session","seq":1,"type":"profile","""
        val payload = """"profile":{"revision":4,"bindings":{"keyboard.enter":"keyboard.escape"}}"""
        val conflict = V2HostFrame.decode("{$prefix$payload,\"updated\":false,\"code\":\"profile_conflict\"}")
        conflict.established(session, 1)
        assertEquals(4, conflict.profile().revision)
        assertEquals("keyboard.escape", conflict.profile().bindings["keyboard.enter"])
        listOf(
            """"profile":{"revision":true,"bindings":{}}""",
            """"profile":{"revision":4,"bindings":[]}""",
            """"profile":{"revision":4,"bindings":{"keyboard.enter":1}}""",
            """$payload,"updated":"true"""",
            """$payload,"updated":true,"code":"profile_conflict"""",
        ).forEach { wrong ->
            assertThrows(Exception::class.java) { V2HostFrame.decode("{$prefix$wrong}").established(session, 1) }
        }
    }

    @Test fun knownMessagesRequireTheirFields() {
        val prefix = """"v":2,"session":"$session","seq":1,"""
        listOf(
            """"type":"snapshot","admission":"accepting","admissionVersion":1,"receiverState":"self","controlEpoch":1,"active":true""",
            """"type":"voice_ready","request":null""",
            """"type":"voice_done","request":"voice-1","cancelled":"true"""",
            """"type":"control_commit","requestId":"bad","controlEpoch":1,"computerId":"010101010101","phoneId":"020202020202"""",
        ).forEach { body ->
            assertThrows(Exception::class.java) { V2HostFrame.decode("{$prefix$body}").established(session, 1) }
        }
    }
}
