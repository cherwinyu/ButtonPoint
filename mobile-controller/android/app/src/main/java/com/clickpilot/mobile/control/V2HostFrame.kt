package com.clickpilot.mobile.control

import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction

/** Parse once at the connection boundary, before applying any host state. */
internal class V2HostFrame private constructor(
    private val fields: Map<String, Any?>,
) {
    val type = text("type", 64)
    fun has(name: String): Boolean = fields.containsKey(name)
    fun text(name: String, max: Int = 128, min: Int = 1): String =
        (fields[name] as? String)?.takeIf { it.length in min..max }
            ?: throw IllegalArgumentException(name)

    fun optionalText(name: String, max: Int = 128): String? =
        if (has(name)) text(name, max) else null

    fun int(name: String): Int = integer(name, Int.MAX_VALUE.toLong()).toInt()
    private fun integer(name: String, max: Long): Long =
        (fields[name] as? NumberToken)?.text?.toLongOrNull()?.takeIf { it in 0..max }
            ?: throw IllegalArgumentException(name)

    fun flag(name: String): Boolean = fields[name] as? Boolean
        ?: throw IllegalArgumentException(name)

    @Suppress("UNCHECKED_CAST")
    fun obj(name: String): Map<String, Any?> =
        fields[name] as? Map<String, Any?> ?: throw IllegalArgumentException(name)

    data class Profile(val revision: Int, val bindings: Map<String, String>)

    fun profile(): Profile {
        val profile = obj("profile")
        val revision = requireNotNull((profile["revision"] as? NumberToken)?.text?.toIntOrNull()?.takeIf { it >= 0 }) {
            "profile_revision"
        }
        val raw = requireNotNull(profile["bindings"] as? Map<*, *>) { "profile_bindings" }
        require(raw.size <= 128)
        val bindings = raw.entries.associate { (id, action) ->
            require(id is String && id.length in 1..128 && action is String && action.length in 1..128)
            id to action
        }
        return Profile(revision, bindings)
    }

    fun handshake() {
        require(!has("seq") && !has("deviceId"))
        when (type) {
            "denied" -> {
                require(!has("session"))
                text("code")
            }
            "ready" -> {
                require(sessionPattern.matches(text("session", 32)))
                address("computerId")
                text("displayName", MAX_FRAME, min = 0)
                int("controlEpoch")
                flag("active")
                admission()
                obj("profile")
                capabilities()
                if (obj("capabilities")["config_profile"] == true) profile()
                if (has("resumeToken")) require(resumePattern.matches(text("resumeToken", 64)))
            }
            else -> error("handshake")
        }
    }

    fun established(expectedSession: String, expectedSequence: Long) {
        require(text("session", 32) == expectedSession)
        require(integer("seq", MAX_SEQUENCE) == expectedSequence)
        when (type) {
            "ready", "denied", "hello" -> error("handshake")
            "snapshot" -> {
                admission()
                receiverState()
                int("controlEpoch")
                val active = flag("active")
                if (active || has("connectionId")) text("connectionId", 128, min = if (active) 1 else 0)
                if (has("capabilities")) capabilities()
            }
            "control_request" -> {
                requestId()
                receiverState()
                int("controlEpoch")
                int("admissionVersion")
            }
            "control_pending" -> {
                requestId()
                require(text("result") in pendingResults)
            }
            "control_commit" -> {
                requestId()
                require(int("controlEpoch") > 0)
                address("computerId")
                address("phoneId")
            }
            "control_ready" -> {
                requestId()
                require(int("controlEpoch") > 0)
            }
            "control_revoke", "control_revoke_ack" -> {
                requestId()
                require(int("controlEpoch") > 0)
                text("connectionId")
                address("computerId")
                if (has("phoneId")) address("phoneId")
                if (type == "control_revoke_ack") flag("invalidated")
            }
            "control_result" -> {
                requestId()
                require(text("result") in terminalResults)
                int("controlEpoch")
                flag("active")
                optionalText("code")
            }
            "voice_ready", "voice_done", "voice_error" -> {
                require(voiceRequestPattern.matches(text("request", 64)))
                optionalText("mode")
                optionalText("code")
                if (has("cancelled")) flag("cancelled")
                if (has("audio")) obj("audio")
                if (has("playback")) obj("playback")
            }
            "profile" -> {
                profile()
                if (has("updated")) flag("updated")
                if (has("code")) require(text("code") == "profile_conflict" && has("updated") && !flag("updated"))
            }
            "error" -> text("code")
        }
    }

    private fun capabilities() {
        val capabilities = obj("capabilities")
        for (key in listOf("voice", "voice_streaming_v2", "drag", "config_profile")) {
            if (key in capabilities) require(capabilities[key] is Boolean) { key }
        }
    }

    private fun admission() {
        require(text("admission") in admissionValues)
        int("admissionVersion")
    }

    private fun receiverState() {
        require(text("receiverState") in receiverStates)
    }

    private fun address(name: String) {
        require(addressPattern.matches(text(name, 12)))
    }

    private fun requestId() {
        require(requestPattern.matches(text("requestId", 36)))
    }

    companion object {
        const val MAX_FRAME = 8192
        private const val MAX_SEQUENCE = 9_007_199_254_740_991L
        private val sessionPattern = Regex("[0-9a-f]{32}")
        private val resumePattern = Regex("[0-9a-f]{64}")
        private val addressPattern = Regex("[0-9A-F]{12}")
        private val requestPattern = Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
        private val voiceRequestPattern = Regex("[A-Za-z0-9_.-]{1,64}")
        private val admissionValues = setOf("accepting", "paused")
        private val receiverStates = setOf("idle", "busy", "self")
        private val pendingResults = setOf("awaiting_confirm", "proceeding")
        private val terminalResults = setOf("committed", "rejected", "cancelled", "expired", "failed", "superseded")

        fun decode(frame: String): V2HostFrame {
            require(frame.toByteArray(Charsets.UTF_8).size in 2..MAX_FRAME)
            val fields = V2Json(frame).read()
            return V2HostFrame(fields).also { require(it.int("v") == 2) }
        }

        fun decodeUtf8(body: ByteArray): String = Charsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT)
            .decode(ByteBuffer.wrap(body))
            .toString()
    }
}

private data class NumberToken(val text: String)

/** Tokenize strict JSON before decoding strings, including object names. */
private class V2Json(source: String) {
    private val lexer = token.matcher(source)
    private val length = source.length
    private var offset = 0
    private var current: String? = null

    fun read(): Map<String, Any?> {
        advance()
        val fields = readObject(0)
        require(current == null)
        return fields
    }

    private fun advance() {
        if (offset == length) {
            current = null
            return
        }
        lexer.region(offset, length)
        require(lexer.lookingAt()) { "json" }
        current = lexer.group(1)
        offset = lexer.end()
    }

    private fun take(expected: String): Boolean {
        if (current != expected) return false
        advance()
        return true
    }

    private fun expect(expected: String) {
        require(take(expected)) { "json" }
    }

    private fun readString(): String {
        val value = current ?: error("json")
        require(value.startsWith('"'))
        advance()
        return escapes.replace(value.substring(1, value.length - 1)) { match ->
            val escaped = match.value[1]
            when (escaped) {
                'b' -> "\b"
                'f' -> "\u000c"
                'n' -> "\n"
                'r' -> "\r"
                't' -> "\t"
                'u' -> match.value.substring(2).toInt(16).toChar().toString()
                else -> escaped.toString()
            }
        }
    }

    private fun readObject(depth: Int): Map<String, Any?> {
        expect("{")
        val values = mutableMapOf<String, Any?>()
        if (take("}")) return values
        do {
            val key = readString()
            require(key !in values) { "duplicate_key" }
            expect(":")
            values[key] = readValue(depth + 1)
        } while (take(","))
        expect("}")
        return values
    }

    private fun readArray(depth: Int): List<Any?> {
        expect("[")
        val values = mutableListOf<Any?>()
        if (take("]")) return values
        do {
            values.add(readValue(depth + 1))
        } while (take(","))
        expect("]")
        return values
    }

    private fun readValue(depth: Int): Any? {
        require(depth <= 32) { "json_depth" }
        return when (val value = current ?: error("json")) {
            "{" -> readObject(depth)
            "[" -> readArray(depth)
            "true", "false", "null" -> {
                advance()
                if (value == "null") null else value == "true"
            }
            else -> {
                if (value.startsWith('"')) return readString()
                require(value.startsWith('-') || value.first() in '0'..'9') { "json" }
                advance()
                NumberToken(value)
            }
        }
    }

    companion object {
        private val escapes = Regex("""\\(?:u[0-9a-fA-F]{4}|.)""")
        private val token = java.util.regex.Pattern.compile(
            """[ \t\r\n]*+(?:([{}\[\],:]|"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*+"|true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?)|\z)""",
        )
    }
}
