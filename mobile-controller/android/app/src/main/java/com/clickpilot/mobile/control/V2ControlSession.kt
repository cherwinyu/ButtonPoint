package com.clickpilot.mobile.control

import org.json.JSONObject
import java.io.InputStream
import java.io.OutputStream
import java.nio.ByteBuffer
import java.util.UUID

/**
 * v2 RFCOMM session used by BluetoothClient. Frames are the same length-prefixed
 * JSON the Windows server_v2 decoder accepts. Motion is released only when the
 * entry's original identity still matches.
 */
class V2ControlSession(private val acceptComputerRequests: Boolean = false) {
    var computerId: String? = null
        private set
    var session: String? = null
        private set
    private var seq = 0
    @Volatile private var ready = false
    var voice: Boolean = false
        private set
    var voiceStreaming: Boolean = false
        private set
    @Volatile var configProfile: Boolean = false
        private set
    var readyFrame: String? = null
        private set
    data class Pending(val type: String, val fields: List<Pair<String, String>>)
    private val outbound = ArrayDeque<Pending>()

    fun hello(): String = ControlProtocol.hello(acceptComputerRequests)

    fun requestFrame(requestId: String, receiverState: String, controlEpoch: Int, admissionVersion: Int): String =
        preview(
            "control_request",
            "requestId" to quote(requestId),
            "receiverState" to quote(receiverState),
            "controlEpoch" to controlEpoch.toString(),
            "admissionVersion" to admissionVersion.toString(),
        )

    fun readyFor(computerId: String): Boolean {
        val current = this.computerId ?: return false
        return ready && current == canonicalComputerId(computerId)
    }

    var generation: Int = 0
        private set
    var observedState: String = "idle"
        private set
    var observedEpoch: Int = 0
        private set
    var observedAdmission: Int = 0
        private set
    private val wake = Object()
    private var signaled = false

    fun canonicalComputerId(value: String): String =
        requireNotNull(ComputerStore.computerId(value)) { "computer" }

    internal fun acceptReady(
        frame: String,
        decoded: V2HostFrame,
        coordinator: ControlCoordinator,
        hintedAddress: String,
        connectionId: String,
        assignedGeneration: Int = -1,
    ) {
        decoded.handshake()
        require(decoded.type == "ready")
        val identity = decoded.text("computerId", 12)
        require(hintedAddress.isBlank() || canonicalComputerId(hintedAddress) == identity)
        session = decoded.text("session", 32)
        generation = if (assignedGeneration >= 0) assignedGeneration else generation + 1
        computerId = identity
        readyFrame = frame
        val caps = decoded.obj("capabilities")
        voice = caps["voice"] == true
        voiceStreaming = caps["voice_streaming_v2"] == true
        configProfile = caps["config_profile"] == true
        observedAdmission = decoded.int("admissionVersion")
        coordinator.connect(identity, connectionId, generation)
        ready = true
    }

    @Volatile var snapshotReady: Boolean = false
        private set

    internal fun updateCapabilities(frame: V2HostFrame): Boolean {
        if (!frame.has("capabilities")) return false
        val original = readyFrame ?: return false
        val fresh = frame.obj("capabilities").filterValues { it is Boolean }
        val ready = JSONObject(original)
        val previous = ready.optJSONObject("capabilities")
        if (previous?.length() == fresh.size && fresh.all { (key, value) -> previous.opt(key) == value }) {
            return false
        }
        voice = fresh["voice"] == true
        voiceStreaming = fresh["voice_streaming_v2"] == true
        configProfile = fresh["config_profile"] == true
        readyFrame = ready.put("capabilities", JSONObject(fresh)).toString()
        return true
    }

    internal fun noteSnapshot(frame: V2HostFrame) {
        observedState = frame.text("receiverState")
        observedEpoch = frame.int("controlEpoch")
        observedAdmission = frame.int("admissionVersion")
        snapshotReady = true
    }

    internal fun applyHost(frame: V2HostFrame, coordinator: ControlCoordinator) {
        when (frame.type) {
            "snapshot" -> noteSnapshot(frame)
            "control_commit" -> coordinator.receiveCommit(
                frame.text("requestId", 36), frame.int("controlEpoch"), frame.text("computerId", 12),
            )
            "control_ready" -> coordinator.receiveComputerReady(frame.text("requestId", 36), frame.int("controlEpoch"))
            "control_result" -> computerId?.let { computer ->
                coordinator.receiveResult(
                    computer, generation, frame.text("requestId", 36), frame.text("result"), frame.optionalText("code"),
                )
            }
        }
    }

    fun resetConnection() {
        seq = 0
        ready = false
        snapshotReady = false
        configProfile = false
        session = null
        computerId = null
        synchronized(wake) {
            outbound.clear()
            signaled = false
        }
    }

    fun wakeWriter() {
        synchronized(wake) {
            signaled = true
            wake.notifyAll()
        }
    }

    fun enqueuePending(type: String, vararg fields: Pair<String, String>) {
        synchronized(wake) {
            outbound.addLast(Pending(type, fields.toList()))
            wake.notifyAll()
        }
    }

    fun stamp(pending: Pending): String {
        val next = synchronized(wake) { seq += 1; seq }
        return flat(
            "v" to "2",
            "type" to quote(pending.type),
            "session" to quote(session ?: error("no_session")),
            "seq" to next.toString(),
            *pending.fields.toTypedArray(),
        )
    }

    private fun preview(type: String, vararg fields: Pair<String, String>): String =
        flat("v" to "2", "type" to quote(type), "session" to quote(session ?: error("no_session")), *fields)

    fun writeFrame(output: OutputStream, json: String) {
        val bytes = json.toByteArray(Charsets.UTF_8)
        require(bytes.size in 2..V2HostFrame.MAX_FRAME)
        val frame = ByteBuffer.allocate(4 + bytes.size).putInt(bytes.size).put(bytes).array()
        output.write(frame)
    }

    fun readFrame(input: InputStream): String {
        val lengthBytes = ByteArray(4)
        readFully(input, lengthBytes)
        val length = ByteBuffer.wrap(lengthBytes).int
        require(length in 2..V2HostFrame.MAX_FRAME)
        val body = ByteArray(length)
        readFully(input, body)
        return V2HostFrame.decodeUtf8(body)
    }

    private fun readFully(input: InputStream, bytes: ByteArray) {
        var offset = 0
        while (offset < bytes.size) {
            val count = input.read(bytes, offset, bytes.size - offset)
            if (count <= 0) error("eof")
            offset += count
        }
    }

    fun sendRequest(
        coordinator: ControlCoordinator,
        computerId: String,
        receiverState: String,
        controlEpoch: Int,
        admissionVersion: Int,
    ): String? {
        if (!readyFor(computerId) || coordinator.incomingOffer() != null) return null
        require(receiverState == "idle" || receiverState == "busy" || receiverState == "self")
        val snapshot = coordinator.request(computerId, receiverState)
        if (snapshot.targetComputerId != computerId || snapshot.code == "peer_unreachable") return null
        val requestId = snapshot.requestId ?: return null
        val frame = requestFrame(requestId, receiverState, controlEpoch, admissionVersion)
        enqueuePending(
            "control_request",
            "requestId" to quote(requestId),
            "receiverState" to quote(receiverState),
            "controlEpoch" to controlEpoch.toString(),
            "admissionVersion" to admissionVersion.toString(),
        )
        return frame
    }

    fun markClosed() {
        ready = false
        snapshotReady = false
        configProfile = false
        session = null
        synchronized(wake) {
            outbound.clear()
            signaled = true
            wake.notifyAll()
        }
    }

    fun requestFromSnapshot(coordinator: ControlCoordinator): String? {
        val id = computerId ?: return null
        return sendRequest(coordinator, id, observedState, observedEpoch, observedAdmission)
    }

    fun takePending(): List<Pending> = synchronized(wake) {
        val copy = outbound.toList()
        outbound.clear()
        copy
    }

    fun awaitPending(waitMs: Long): List<Pending> {
        synchronized(wake) {
            val deadline = System.currentTimeMillis() + waitMs
            while (outbound.isEmpty() && !signaled) {
                val left = deadline - System.currentTimeMillis()
                if (left <= 0) break
                wake.wait(left)
            }
            signaled = false
            val copy = outbound.toList()
            outbound.clear()
            return copy
        }
    }

    private fun flat(vararg pairs: Pair<String, String>): String =
        pairs.joinToString(prefix = "{", postfix = "}") { (key, value) -> "\"$key\":$value" }

    private fun quote(value: String): String = "\"$value\""

    companion object {
        val SERVICE_UUID: UUID = UUID.fromString(ControlProtocol.SERVICE_UUID)
    }
}
