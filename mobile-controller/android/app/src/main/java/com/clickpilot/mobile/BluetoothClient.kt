package com.clickpilot.mobile

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothSocket
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Base64
import android.util.Log
import org.json.JSONObject
import org.json.JSONTokener
import java.io.DataInputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import com.clickpilot.mobile.control.ComputerStore
import com.clickpilot.mobile.control.ControlCoordinator
import com.clickpilot.mobile.control.V2ControlSession
import com.clickpilot.mobile.control.V2Phone
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** Secure, bonded-only RFCOMM. Boolean sends mean queued, never remote completion.
 * A new socket always retires all work from the previous connection.
 * Caller owns BLUETOOTH_CONNECT permission and must stop recording on lifecycle loss.
 */
class BluetoothClient internal constructor(
    private val listener: Listener,
    private val beforeDispatch: (String) -> Unit = {},
    private val acceptComputerRequests: Boolean = false,
) : AutoCloseable {
    interface Listener {
        fun onStatus(status: String)
        fun onMessage(message: JSONObject)
    }
    companion object {
        val SERVICE_UUID: UUID = UUID.fromString("34887e25-a743-4d02-84c3-19f19d8cca32")
        private const val MIN_FRAME = 2
        private const val MAX_FRAME = 8192
        private const val MAX_PCM = 1920
        private const val MOTION_INTERVAL_MS = 25L
        private const val LINK_LOG = "ButtonPointRecovery"
        internal const val VOICE_FINISH_TIMEOUT_MS = 90_000L
        internal const val VOICE_SEND_TIMEOUT_MS = 1_500L
        internal const val STREAMING_MODE = "streaming_v2"
        private val CONTROL_SWITCH_PHASES = setOf(
            ControlCoordinator.Phase.AWAITING, ControlCoordinator.Phase.PROCEEDING, ControlCoordinator.Phase.COMMITTING,
        )
    }
    private class Connection(val epoch: Long, val socket: BluetoothSocket) {
        var touchToken: Long? = null
        var pointerGestureSupported = false
        var pointerGesture: Long? = null
        var lastPointerGesture = 0L

        val queue = MotionQueue<JSONObject>(64, BuildConfig.AXON_POINTER_CANDIDATE)
        @Volatile var session: String? = null
        @Volatile var phase = "socket_created"
        @Volatile var lastReceive = SystemClock.elapsedRealtime()
        val started = lastReceive
        val usedRequests = HashSet<String>()
        var request: String? = null
        var voiceStartDispatched = false
        var dragDispatched = false
        var voiceState = "idle"
        var voiceDeadline = 0L
        var voiceSendDeadline = 0L
        var streamingCapable = false
        @Volatile var fixedQaSource = false
        @Volatile var fixedQaTiming: FixedSourceTiming? = null
        var fixedQaLastDataAt = 0L
        var fixedQaTimingNotices = 0
        var voiceMode: String? = null
        var voiceLedger: VoiceSampleLedger? = null
        var voiceGeneration = 0L
        var seq = 0L
    }
    private class PendingWrite(val packet: JSONObject, val voiceGeneration: Long?)
    @Volatile private var controlPhone: V2Phone? = null
    private val controlAttempts = mutableMapOf<String, ControlAttempt>()
    private var pendingControlSwitch: ControlSwitch? = null

    private data class ControlSwitch(
        val computer: String,
        val coordinator: ControlCoordinator,
        val attempt: ControlAttempt?,
        val generation: Int?,
    ) {
        fun belongsTo(linkGeneration: Int) = (generation ?: attempt?.link?.generation) == linkGeneration
    }

    internal interface ControlSocket : AutoCloseable {
        fun connect()
        val input: InputStream
        val output: OutputStream
    }

    private class ControlAttempt(
        val socket: ControlSocket,
        val phone: V2Phone,
        val epoch: Long,
    ) {
        val finished = CountDownLatch(1)
        var link: V2Phone.Link? = null
        var switchCancelled = false
        private val released = AtomicBoolean()

        fun closeSocket() {
            if (released.compareAndSet(false, true)) runCatching { socket.close() }
        }

        fun close() {
            finished.countDown()
            link?.close() ?: closeSocket()
        }
    }
    private var v2Ledger: VoiceSampleLedger? = null
    private var v2FixedQa = false

    internal fun controlReady(address: String): Boolean = controlPhone?.linkFor(address) != null

    internal fun controlReceiverState(address: String): String? =
        controlPhone?.linkFor(address)?.session?.takeIf { it.snapshotReady }?.observedState

    internal fun controlSwitchOpening(): String? = synchronized(lock) { pendingControlSwitch?.computer }

    internal fun controlProfileGeneration(computer: String): Int? = controlPhone?.profileGeneration(computer)

    internal fun configGet(computer: String, generation: Int): Boolean =
        synchronized(lock) { controlPhone?.configGet(computer, generation) == true }

    internal fun configUpdate(computer: String, generation: Int, revision: Int, bindings: JSONObject): Boolean =
        synchronized(lock) { controlPhone?.configUpdate(computer, generation, revision, bindings) == true }

    internal fun hasControlConnections(addresses: Iterable<String>): Boolean = synchronized(lock) {
        controlAttempts.isNotEmpty() || addresses.any(::controlReady)
    }

    internal fun attachControl(phone: V2Phone) = synchronized(lock) {
        attachControlLocked(phone)
    }

    private fun attachControlLocked(phone: V2Phone) {
        controlPhone = phone
        phone.setInputEnabled(inputEnabled)
        watchHost(phone)
    }

    private fun watchHost(phone: V2Phone) {
        watchVoice(phone)
        phone.onProfileMessage = { computer, generation, incoming ->
            val message = JSONObject().put("type", incoming.type)
                .put("computerId", computer).put("connectionGeneration", generation)
            if (incoming.type == "profile") {
                val profile = incoming.profile()
                message.put("profile", JSONObject().put("revision", profile.revision).put("bindings", JSONObject(profile.bindings)))
                if (incoming.has("updated")) message.put("updated", incoming.flag("updated"))
            }
            incoming.optionalText("code")?.let { message.put("code", it) }
            main.post {
                if (isCurrentControlMessage(phone, computer, generation)) listener.onMessage(message)
            }
        }
        phone.onControlState = { computer, generation ->
            main.post {
                var failed: ControlSwitch? = null
                val relevant = synchronized(lock) {
                    val current = phone.linkFor(computer)
                    if (controlPhone !== phone || (current != null && current.generation != generation)) {
                        false
                    } else {
                        if (current != null) {
                            dispatchControlSwitch(computer, current)
                        } else {
                            // Link.close can reach the UI before awaitReady wakes up. Retire only
                            // its own attempt so session cleanup cannot erase the denial notice later.
                            controlAttempts[computer]?.takeIf { it.link?.generation == generation }?.let {
                                retireControlAttemptLocked(computer, it)
                            }
                        }
                        val intent = pendingControlSwitch
                        if (current == null && intent?.computer == computer && intent.belongsTo(generation)) {
                            pendingControlSwitch = null
                            failed = intent
                        }
                        true
                    }
                }
                if (relevant) notifyControlState(failed)
            }
        }
        phone.onReady = { frame, generation ->
            val json = JSONObject(frame).put("connectionGeneration", generation)
            main.post {
                if (isCurrentControlMessage(phone, json.optString("computerId"), generation)) {
                    listener.onMessage(json)
                }
            }
        }
    }

    private fun watchVoice(phone: V2Phone) {
        phone.onVoice = { type, request, computer, generation, mode, code ->
            val frame = JSONObject().put("type", type).put("request", request)
                .put("computerId", computer).put("connectionGeneration", generation)
            if (mode != null) frame.put("mode", mode)
            if (code != null) frame.put("code", code)
            main.post {
                if (isCurrentControlMessage(phone, computer, generation)) listener.onMessage(frame)
            }
        }
    }
    private fun isCurrentControlMessage(phone: V2Phone, computer: String, generation: Int): Boolean =
        controlPhone === phone && phone.linkFor(computer)?.generation == generation

    private val lock = Any()
    private val main = Handler(Looper.getMainLooper())
    private var epoch = 0L
    private var touchSerial = 0L
    private var closed = false
    private var inputEnabled = false
    private var current: Connection? = null

    fun isReady(): Boolean = synchronized(lock) {
        if (closed) return false
        controlPhone?.isReady() == true || current?.session != null
    }
    fun controlGeneration(): Int? = synchronized(lock) { controlPhone?.activeLink()?.generation }

    fun pendingVoiceRequest(): String? = synchronized(lock) {
        controlPhone?.activeLink()?.voiceRequest ?: current?.request
    }
    fun isStreamingVoice(request: String): Boolean = synchronized(lock) {
        val link = controlPhone?.activeLink()
        if (link?.voiceRequest == request) return link.voiceMode == STREAMING_MODE
        current?.let { it.request == request && it.voiceMode == STREAMING_MODE } == true
    }

    /** Only the resumed, focused controller may create new input. Keep the transport alive. */
    fun setInputEnabled(enabled: Boolean) = synchronized(lock) {
        if (inputEnabled == enabled) return@synchronized
        inputEnabled = enabled
        controlPhone?.setInputEnabled(enabled)
        if (!enabled) controlPhone?.activeLink()?.voiceRequest?.let { controlPhone?.voiceCancel(it) }
        val c = current ?: return@synchronized
        if (enabled || c.session == null) return@synchronized
        c.touchToken = null
        c.queue.clearMotion()
        if (!finishPointerGesture(c, true)) return@synchronized
        c.queue.removePackets { it.optString("type") in setOf("action", "drag") }
        if (c.dragDispatched) enqueue(c, JSONObject().put("type", "drag").put("enabled", false))
        c.request?.let { voiceCancel(it) }
    }

    private fun status(generation: Long, text: String) {
        main.post { if (synchronized(lock) { epoch == generation }) listener.onStatus(text) }
    }
    private fun message(c: Connection, json: JSONObject) {
        main.post { if (synchronized(lock) { current === c }) listener.onMessage(json) }
    }
    private fun live(c: Connection): Boolean = synchronized(lock) { current === c && !closed }

    /**
     * Opens the v2 control UUID. The page calls [requestControl] only after this
     * session has a ready frame; otherwise the phone reports that no control session exists.
     */
    @SuppressLint("MissingPermission")
    internal fun connectControl(device: BluetoothDevice, coordinator: ControlCoordinator, computerId: String) {
        val address = try {
            ComputerStore.computerId(device.address) ?: return
        } catch (exc: SecurityException) {
            controlConnectFailed("bluetooth_permission", exc)
            return
        }
        if (address != ComputerStore.computerId(computerId)) return
        connectControlTransport(address, coordinator) {
            val socket = device.createRfcommSocketToServiceRecord(V2ControlSession.SERVICE_UUID)
            object : ControlSocket {
                override fun connect() = socket.connect()
                override val input get() = socket.inputStream
                override val output get() = socket.outputStream
                override fun close() = socket.close()
            }
        }
    }

    internal fun connectControlTransport(
        address: String,
        coordinator: ControlCoordinator,
        timeoutMs: Long = 8_000,
        createSocket: () -> ControlSocket,
    ) {
        val computer = ComputerStore.computerId(address) ?: return
        val (attempt, replaced) = synchronized(lock) {
            if (closed || controlReady(computer)) return
            // A cancelled switch may still establish a standby connection. An explicit
            // retry before it is ready needs its own handshake and timeout.
            if (controlAttempts[computer]?.switchCancelled == false) return
            val socket = try {
                createSocket()
            } catch (exc: Exception) {
                controlConnectFailed("socket_unavailable", exc)
                return
            }
            val phone = controlPhone ?: V2Phone(coordinator, acceptComputerRequests).also(::attachControlLocked)
            val next = ControlAttempt(socket, phone, epoch)
            next to controlAttempts.put(computer, next)
        }
        replaced?.close()
        thread("bt-v2-watchdog") {
            if (!attempt.finished.await(timeoutMs, TimeUnit.MILLISECONDS)) {
                finishControlAttempt(computer, attempt, "timeout")
            }
        }
        thread("bt-v2-connect") {
            try {
                if (attempt.finished.count == 0L) return@thread
                attempt.socket.connect()
                val input = attempt.socket.input
                val output = attempt.socket.output
                val link = synchronized(lock) {
                    if (controlAttempts[computer] !== attempt) return@thread
                    attempt.phone.open(input, output, computer, attempt::closeSocket).also { attempt.link = it }
                }
                val error = if (link.awaitReady(timeoutMs)) null else link.denialCode ?: "protocol_failure"
                finishControlAttempt(computer, attempt, error)
            } catch (exc: Exception) {
                finishControlAttempt(computer, attempt, "read_or_connect_failed", exc)
            }
        }
    }

    private fun retireControlAttemptLocked(computer: String, attempt: ControlAttempt): Boolean {
        if (controlAttempts[computer] !== attempt) return false
        controlAttempts.remove(computer)
        attempt.finished.countDown()
        return true
    }

    private fun finishControlAttempt(
        computer: String,
        attempt: ControlAttempt,
        error: String?,
        exc: Exception? = null,
    ) {
        synchronized(lock) {
            if (!retireControlAttemptLocked(computer, attempt)) return
        }
        if (error == null) {
            status(attempt.epoch, "ready")
        } else {
            attempt.close()
            controlConnectFailed(error, exc)
            main.post {
                val failed = synchronized(lock) {
                    pendingControlSwitch?.takeIf { it.attempt === attempt }?.also { pendingControlSwitch = null }
                }
                notifyControlState(failed)
            }
        }
    }

    // Link closure and the connect worker can finish in either order. Only
    // the callback that consumed the matching switch can report its failure.
    private fun notifyControlState(failed: ControlSwitch?) {
        val message = JSONObject().put("type", if (failed == null) "control_state" else "control_connect_failed")
        failed?.attempt?.link?.denialCode?.let { message.put("code", it) }
        listener.onMessage(message)
    }

    private fun controlConnectFailed(reason: String, error: Exception? = null) {
        Log.i(LINK_LOG, "stage=v2_connect result=$reason exception=${error?.javaClass?.simpleName} ms=${SystemClock.elapsedRealtime()}")
    }

    internal fun removeControlComputer(address: String) {
        val computer = ComputerStore.computerId(address) ?: return
        val (attempt, phone) = synchronized(lock) {
            if (pendingControlSwitch?.computer == computer) pendingControlSwitch = null
            controlAttempts.remove(computer) to controlPhone
        }
        attempt?.close()
        phone?.closeComputer(computer)
    }

    internal fun requestControlWhenReady(coordinator: ControlCoordinator, address: String): Boolean = synchronized(lock) {
        val computer = ComputerStore.computerId(address) ?: return false
        val current = coordinator.snapshot()
        if (current.active?.computerId == computer) return false
        if (current.phase in CONTROL_SWITCH_PHASES) return current.targetComputerId == computer
        val link = controlPhone?.linkFor(computer)
        val attempt = controlAttempts[computer]
        if (link == null && (attempt == null || attempt.switchCancelled)) return false
        val queued = pendingControlSwitch
        if (queued?.computer == computer &&
            ((attempt != null && queued.attempt === attempt) || (link != null && queued.belongsTo(link.generation)))) return true
        pendingControlSwitch = ControlSwitch(computer, coordinator, attempt, link?.generation)
        if (link != null) dispatchControlSwitch(computer, link)
        true
    }

    private fun dispatchControlSwitch(computer: String, link: V2Phone.Link) {
        val intent = pendingControlSwitch ?: return
        if (intent.computer != computer || !intent.belongsTo(link.generation) || !link.session.snapshotReady) return
        pendingControlSwitch = null
        if (intent.coordinator.snapshot().phase !in CONTROL_SWITCH_PHASES) link.requestFromSnapshot()
    }

    internal fun cancelOpeningControlSwitch(): Boolean = synchronized(lock) {
        val opening = pendingControlSwitch ?: return false
        opening.attempt?.switchCancelled = true
        pendingControlSwitch = null
        true
    }

    internal fun respondToControlOffer(offer: ControlCoordinator.IncomingOffer, accept: Boolean): Boolean =
        synchronized(lock) { controlPhone?.respondToOffer(offer, accept) == true }

    internal fun cancelControlRequest(): Boolean = synchronized(lock) {
        cancelOpeningControlSwitch() || controlPhone?.cancelRequest() == true
    }

    @SuppressLint("MissingPermission")
    internal fun connect(device: BluetoothDevice, resumeToken: String? = null) {
        require(resumeToken == null || RFCOMM_RESUME_TOKEN.matches(resumeToken))
        val connectTimeoutMs = if (resumeToken == null) 15_000L else 8_000L
        retire(notify = false)
        val c: Connection
        synchronized(lock) {
            if (closed) return
            Log.i(LINK_LOG, "epoch=$epoch stage=socket_create_start resume=${resumeToken != null} ms=${SystemClock.elapsedRealtime()}")
            try {
                if (device.bondState != BluetoothDevice.BOND_BONDED) {
                    setupFailed("device_not_bonded")
                    return
                }
                c = Connection(epoch, device.createRfcommSocketToServiceRecord(SERVICE_UUID))
                current = c
            } catch (exc: SecurityException) {
                setupFailed("bluetooth_permission", exc)
                return
            } catch (exc: IOException) {
                setupFailed("socket_unavailable", exc)
                return
            } catch (exc: IllegalStateException) {
                setupFailed("socket_unavailable", exc)
                return
            } catch (exc: RuntimeException) {
                setupFailed("protocol_failure", exc)
                return
            }
        }
        trace(c, "socket_created")
        status(c.epoch, "connecting")
        thread("bt-watchdog") {
            while (live(c)) {
                Thread.sleep(250)
                val now = SystemClock.elapsedRealtime()
                val voiceExpired = synchronized(lock) {
                    c.request != null && (now > c.voiceDeadline ||
                        (c.voiceSendDeadline != 0L && now > c.voiceSendDeadline))
                }
                if (voiceExpired) { fail(c, "voice_timeout"); break }
                if ((c.session == null && now - c.started > connectTimeoutMs) ||
                    (c.session != null && now - c.lastReceive > 5000)) {
                    fail(c, "timeout")
                    break
                }
            }
        }
        thread("bt-connect-read") {
            try {
                trace(c, "socket_connect_start")
                c.socket.connect()
                if (!live(c)) return@thread
                trace(c, "hello")
                val input = DataInputStream(c.socket.inputStream)
                val output = c.socket.outputStream
                val hello = JSONObject().put("v", 1).put("type", "hello")
                if (resumeToken != null) hello.put("resume_token", resumeToken)
                write(output, hello)
                val ready = read(input)
                if (ready.optString("type") == "denied") {
                    fail(c, if (resumeToken == null) "denied" else "resume_denied")
                    return@thread
                }
                val session = ready.optString("session")
                require(ready.optString("type") == "ready" &&
                    session.matches(Regex("[0-9a-fA-F]{16,128}"))) { "invalid_handshake" }
                synchronized(lock) {
                    if (current !== c) return@thread
                    c.pointerGestureSupported = BuildConfig.AXON_POINTER_CANDIDATE &&
                        ready.optJSONObject("capabilities")?.optBoolean("pointer_gesture") == true
                    c.session = session
                    c.streamingCapable = ready.optJSONObject("capabilities")?.opt("voice_streaming_v2") == true
                    c.lastReceive = SystemClock.elapsedRealtime()
                }
                trace(c, "ready")
                status(c.epoch, "ready")
                message(c, ready)
                thread("bt-write") {
                    try {
                        val heartbeat = HeartbeatSchedule(SystemClock.elapsedRealtime())
                        var nextMotion = 0L
                        writerLoop@ while (live(c)) {
                            val entry = heartbeat.poll(c.queue, SystemClock.elapsedRealtime())
                            if (entry is MotionQueue.Entry.Motion && entry.touchTimeMillis == null) {
                                // Keep sustained motion from filling the platform's Bluetooth queue.
                                c.queue.awaitMotionSlot(entry, nextMotion - SystemClock.elapsedRealtime())
                            }
                            var timing: FixedSourceTiming? = null
                            val dequeued = if (c.fixedQaTiming != null) System.nanoTime() else 0L
                            var qaVoiceWrite = false
                            val pending = synchronized(lock) {
                                if (current !== c) return@thread
                                val next = if (entry == null) JSONObject().put("type", "ping") else
                                    c.queue.resolve(entry) { kind, dx, dy ->
                                        JSONObject().put("type", kind.packetType).put("dx", dx).put("dy", dy).also { msg ->
                                            (entry as? MotionQueue.Entry.Motion)?.pointerGesture?.let {
                                                msg.put("gesture", it)
                                            }
                                        }
                                    } ?: return@synchronized null
                                if (next.has("request") && next.optString("request") != c.request) return@synchronized null
                                qaVoiceWrite = c.fixedQaTiming != null && next.optString("request") == c.request
                                if (qaVoiceWrite && next.has("frame_seq")) timing = c.fixedQaTiming
                                PendingWrite(next, if (next.has("request")) c.voiceGeneration else null)
                            } ?: continue@writerLoop
                            beforeDispatch(pending.packet.optString("type"))
                            val packet = synchronized(lock) {
                                if (current !== c) return@thread
                                val next = pending.packet
                                if (pending.voiceGeneration != null &&
                                    (pending.voiceGeneration != c.voiceGeneration || next.optString("request") != c.request)) {
                                    return@synchronized null
                                }
                                // This is the final dispatch boundary. Cancel can discard a resolved
                                // frame until here. A frame already handed to the OS cannot be recalled.
                                check(c.seq < Long.MAX_VALUE) { "sequence_exhausted" }
                                when (next.optString("type")) {
                                    "voice_start" -> c.voiceStartDispatched = true
                                    "drag" -> c.dragDispatched = next.optBoolean("enabled")
                                }
                                next.put("v", 1).put("session", session).put("seq", ++c.seq)
                            } ?: continue@writerLoop
                            val writeStartedAt = if (qaVoiceWrite) System.nanoTime() else 0L
                            timing?.mark('D', packet.getInt("frame_seq"), packet.getInt("sample_offset"),
                                dequeued, writeStartedAt)
                            val terminalTiming = c.fixedQaTiming.takeIf { qaVoiceWrite }
                            val terminalStage = when (if (terminalTiming != null) packet.optString("type") else null) {
                                "voice_end" -> 'E'
                                "voice_cancel" -> 'C'
                                else -> null
                            }
                            if (terminalStage != null) terminalTiming?.mark(terminalStage, 0, 0, writeStartedAt)
                            write(output, packet, timing)
                            val writeFinishedAt = if (writeStartedAt != 0L) System.nanoTime() else 0L
                            if (terminalStage != null) terminalTiming?.mark(terminalStage, 1, 0, writeStartedAt, writeFinishedAt)
                            if (qaVoiceWrite) {
                                when (packet.optString("type")) {
                                    "voice_end" -> android.util.Log.i("ButtonPointRealtimeQA",
                                        "last_data_sent_ns=" + c.fixedQaLastDataAt + " end_sent_ns=$writeFinishedAt")
                                    "voice_cancel" -> android.util.Log.i("ButtonPointRealtimeQA", "cancel_sent_ns=$writeFinishedAt")
                                }
                            }
                            synchronized(lock) {
                                if (current === c && writeStartedAt != 0L && packet.optString("request") == c.request) {
                                    val now = writeFinishedAt
                                    when (packet.optString("type")) {
                                        "voice_data" -> {
                                            if (c.fixedQaLastDataAt == 0L) android.util.Log.i("ButtonPointRealtimeQA", "first_data_sent_ns=$now")
                                            val gap = if (c.fixedQaLastDataAt == 0L) 0L else now - c.fixedQaLastDataAt
                                            val elapsed = now - writeStartedAt
                                            if ((gap >= 50_000_000L || elapsed >= 30_000_000L) && c.fixedQaTimingNotices < 8) {
                                                c.fixedQaTimingNotices++
                                                android.util.Log.i("ButtonPointRealtimeQA",
                                                    "data_timing frame=" + packet.getInt("frame_seq") +
                                                        " write_begin_ns=$writeStartedAt write_end_ns=$now gap_ns=$gap")
                                            }
                                            c.fixedQaLastDataAt = now
                                        }
                                    }
                                }
                                if (current === c && packet.optString("type") == "voice_end" &&
                                    packet.optString("request") == c.request) c.voiceSendDeadline = 0L
                            }
                            if (BuildConfig.DEBUG && BuildConfig.AXON_POINTER_CANDIDATE &&
                                android.util.Log.isLoggable("ButtonPointW2", android.util.Log.DEBUG) &&
                                (packet.has("gesture") || packet.optString("type") == "scroll")) {
                                android.util.Log.d("ButtonPointW2", "sent seq=${packet.optLong("seq")} " +
                                    "gesture=${packet.optLong("gesture")} type=${packet.optString("type")} " +
                                    "x=${packet.optInt("dx")} y=${packet.optInt("dy")}")
                            }
                            when (entry) {
                                null -> heartbeat.pingSent(SystemClock.elapsedRealtime())
                                is MotionQueue.Entry.Motion -> if (entry.touchTimeMillis == null) {
                                    nextMotion = SystemClock.elapsedRealtime() + MOTION_INTERVAL_MS
                                }
                                else -> Unit
                            }
                        }
                    } catch (exc: MotionQueue.StaleTouchpadMotion) { fail(c, "send_queue_full", exc) }
                    catch (exc: IOException) { fail(c, "write_failed", exc) }
                    catch (exc: SecurityException) { fail(c, "bluetooth_permission", exc) }
                    catch (exc: Exception) { fail(c, "protocol_failure", exc) }
                }
                while (live(c)) {
                    val incoming = read(input)
                    if (incoming.has("session")) require(incoming.optString("session") == session)
                    c.lastReceive = SystemClock.elapsedRealtime()
                    val type = incoming.optString("type")
                    var deliver = true
                    var timingToFinish: Pair<FixedSourceTiming, String>? = null
                    synchronized(lock) {
                        if (current !== c) return@thread
                        if (type in setOf("voice_ready", "voice_done", "voice_error")) {
                            if (incoming.optString("request") != c.request) deliver = false
                            else if (type == "voice_ready") {
                                if (c.voiceState == "starting") {
                                    require(c.voiceMode != STREAMING_MODE || incoming.optString("mode") == STREAMING_MODE) {
                                        "voice_mode_not_confirmed"
                                    }
                                    c.voiceState = "recording"
                                    c.voiceDeadline = SystemClock.elapsedRealtime() + 120000
                                }
                                else deliver = false
                            } else if (type == "voice_done" && c.voiceMode == STREAMING_MODE &&
                                c.voiceState == "cancelling" && incoming.opt("cancelled") != true) {
                                // A success already in flight cannot overwrite a later local cancel.
                                deliver = false
                            } else {
                                c.fixedQaTiming?.let { timing ->
                                    val reason = when {
                                        c.voiceState == "cancelling" -> "cancelled"
                                        type == "voice_error" -> "host_error"
                                        incoming.opt("cancelled") == true -> "cancelled"
                                        else -> "completed"
                                    }
                                    timingToFinish = timing to reason
                                    c.fixedQaTiming = null
                                }
                                c.queue.removePackets { it.optString("request") == c.request }
                                c.request = null
                                c.voiceState = "idle"
                                c.voiceSendDeadline = 0L
                                c.voiceLedger = null
                            }
                        }
                    }
                    // The service can receive the reply after the Activity detaches.
                    timingToFinish?.let { (timing, reason) -> timing.finish(reason) }
                    if (deliver) message(c, incoming)
                }
            } catch (exc: IOException) { fail(c, "read_or_connect_failed", exc) }
            catch (exc: SecurityException) { fail(c, "bluetooth_permission", exc) }
            catch (exc: Exception) { fail(c, "protocol_failure", exc) }
        }
    }

    private fun setupFailed(reason: String, error: Exception? = null) {
        Log.i(LINK_LOG, "epoch=$epoch stage=socket_create_end result=$reason exception=${error?.javaClass?.simpleName} ms=${SystemClock.elapsedRealtime()}")
        status(epoch, "error:$reason")
    }

    private fun trace(c: Connection, phase: String) {
        c.phase = phase
        Log.i(LINK_LOG, "epoch=${c.epoch} stage=$phase ms=${SystemClock.elapsedRealtime()}")
    }

    private fun thread(name: String, block: () -> Unit) {
        Thread(block, "buttonpoint-$name").apply { isDaemon = true; start() }
    }
    private fun fail(c: Connection, reason: String, error: Exception? = null, deferSocketClose: Boolean = false) {
        synchronized(lock) {
            if (current !== c) return
            current = null
            c.session = null
            c.queue.clear()
            c.request = null
        }
        Log.i(LINK_LOG, "epoch=${c.epoch} stage=${c.phase} result=$reason exception=${error?.javaClass?.simpleName} ms=${SystemClock.elapsedRealtime()}")
        if (deferSocketClose) thread("bt-failed-close") { closeSocket(c) } else closeSocket(c)
        status(c.epoch, "error:$reason")
    }
    fun disconnect() = retire(notify = true)
    internal fun suspendLink() = retire(notify = false)
    private fun retire(notify: Boolean) {
        val old: Connection?
        val phone: V2Phone?
        val attempts: List<ControlAttempt>
        val generation: Long
        synchronized(lock) {
            generation = ++epoch
            old = current
            current = null
            old?.queue?.clear()
            old?.session = null
            old?.request = null
            phone = controlPhone
            controlPhone = null
            attempts = controlAttempts.values.toList()
            controlAttempts.clear()
            pendingControlSwitch = null
            v2Ledger = null
            v2FixedQa = false
            if (BuildConfig.AXON_STOP_QA && old != null) {
                Log.i("ButtonPointStopQa", "gate_closed ns=${SystemClock.elapsedRealtimeNanos()}")
            }
        }
        old?.let(::closeSocket)
        attempts.forEach { it.close() }
        phone?.closeAll()
        if (notify) status(generation, "disconnected")
    }

    private fun closeSocket(c: Connection) {
        try {
            c.socket.close()
            trace(c, "socket_closed")
        } catch (exc: Exception) {
            Log.i(LINK_LOG, "epoch=${c.epoch} stage=socket_close_failed exception=${exc.javaClass.simpleName} ms=${SystemClock.elapsedRealtime()}")
        }
    }
    override fun close() {
        synchronized(lock) { closed = true }
        disconnect()
        status(synchronized(lock) { epoch }, "closed")
    }
    // Only bounded application messages may enter the writer queue. Never block UI/audio threads.
    private fun enqueue(c: Connection, packet: JSONObject): Boolean {
        if (packet.toString().toByteArray(Charsets.UTF_8).size > MAX_FRAME - 256) return false
        if (!c.queue.offer(packet)) {
            // A capture producer must never wait for native link teardown.
            fail(c, "send_queue_full", deferSocketClose = true)
            return false
        }
        return true
    }
    private fun send(type: String, fields: JSONObject = JSONObject()): Boolean = synchronized(lock) {
        val c = current ?: return false
        if (c.session == null) return false
        if (!inputEnabled && type !in setOf("config_get", "config_update")) return false
        enqueue(c, fields.put("type", type))
    }
    fun configGet(): Boolean = send("config_get")
    fun configUpdate(revision: Int, bindings: JSONObject): Boolean = revision >= 0 &&
        send("config_update", JSONObject().put("revision", revision)
            .put("bindings", JSONObject(bindings.toString())))
    fun sendAction(id: String, requireLiteral: Boolean = false): Boolean {
        if (id.length !in 1..128) return false
        synchronized(lock) {
            val v2 = controlPhone
            if (v2?.isReady() == true) return v2.sendAction(id, requireLiteral)
        }
        val payload = JSONObject().put("id", id)
        if (requireLiteral) payload.put("expected", id)
        return synchronized(lock) {
            val c = current ?: return false
            if (c.pointerGesture != null && !finishPointerGesture(c, false)) return false
            send("action", payload)
        }
    }
    private fun touchpad(kind: MotionQueue.MotionKind, dx: Int, dy: Int, touchToken: Long): Boolean = synchronized(lock) {
        val c = current ?: return false
        if (!inputEnabled || c.session == null || c.touchToken != touchToken) return false
        if (c.pointerGestureSupported && kind == MotionQueue.MotionKind.MOVE && c.pointerGesture == null) {
            if (!startPointerGesture(c)) return false
        } else if (kind == MotionQueue.MotionKind.SCROLL && c.pointerGesture != null) {
            if (!finishPointerGesture(c, false)) return false
        }
        val accepted = c.queue.touchpad(kind, dx, dy, c.pointerGesture)
        if (!accepted && BuildConfig.AXON_POINTER_CANDIDATE) fail(c, "send_queue_full", deferSocketClose = true)
        accepted
    }
    private fun startPointerGesture(c: Connection): Boolean {
        if (!c.pointerGestureSupported || c.pointerGesture != null) return true
        val ident = ++c.lastPointerGesture
        if (!enqueue(c, JSONObject().put("type", "pointer_begin").put("gesture", ident))) return false
        c.pointerGesture = ident
        return true
    }

    private fun finishPointerGesture(c: Connection, canceled: Boolean): Boolean {
        c.queue.endTouchpadGesture()
        val ident = c.pointerGesture ?: return true
        c.pointerGesture = null
        if (canceled) c.queue.cancelPointerGesture(ident)
        return enqueue(c, JSONObject().put("type", if (canceled) "pointer_cancel" else "pointer_end").put("gesture", ident))
    }

    internal fun beginTouchpadGesture(): Long? = synchronized(lock) {
        if (inputEnabled && controlPhone?.isReady() == true) return controlPhone?.beginTouch()
        val c = current?.takeIf { inputEnabled && it.session != null } ?: return null
        if (!finishPointerGesture(c, true) || !startPointerGesture(c)) return null
        (++touchSerial).also { c.touchToken = it }
    }

    internal fun endTouchpadGesture(touchToken: Long, canceled: Boolean = false, segmentOnly: Boolean = false) {
        synchronized(lock) {
            if (controlPhone?.endTouchpadGesture(touchToken, canceled, segmentOnly) == true) return@synchronized
            current?.takeIf { it.touchToken == touchToken && it.session != null }?.let {
                if (!segmentOnly) it.touchToken = null
                finishPointerGesture(it, canceled)
            }
        }
    }

    fun move(dx: Int, dy: Int, touchToken: Long): Boolean {
        if (synchronized(lock) { controlPhone?.isReady() == true }) return controlPhone?.move(dx, dy, touchToken) == true
        return touchpad(MotionQueue.MotionKind.MOVE, dx, dy, touchToken)
    }
    internal fun beginStickMotion(): MotionQueue.Gesture? = synchronized(lock) {
        current?.takeIf { inputEnabled && it.session != null }?.queue?.begin()
    }
    internal fun stickMove(gesture: MotionQueue.Gesture, dx: Int, dy: Int) = synchronized(lock) {
        current?.queue?.move(gesture, dx, dy)
    }
    internal fun recenterStickMotion(gesture: MotionQueue.Gesture) = synchronized(lock) {
        current?.queue?.recenter(gesture)
    }
    internal fun endStickMotion(gesture: MotionQueue.Gesture) = synchronized(lock) {
        current?.queue?.stop(gesture)
    }
    fun cancelMotion() = synchronized(lock) {
        controlPhone?.cancelMotion()
        current?.let {
            it.touchToken = null
            it.queue.clearMotion()
            finishPointerGesture(it, true)
        }
        Unit
    }
    fun scroll(dx: Int, dy: Int, touchToken: Long): Boolean {
        if (synchronized(lock) { controlPhone?.isReady() == true }) return controlPhone?.scroll(dx, dy, touchToken) == true
        return touchpad(MotionQueue.MotionKind.SCROLL, dx, dy, touchToken)
    }
    fun drag(enabled: Boolean): Boolean = send("drag", JSONObject().put("enabled", enabled))
    internal fun voiceRequestLimitReached(): Boolean = synchronized(lock) {
        val phone = controlPhone
        if (phone?.isReady() == true) phone.voiceRequestLimitReached()
        else current?.usedRequests?.size?.let { it >= 1024 } == true
    }

    internal fun voiceStart(
        request: String, profile: String? = null, fixedQaSource: Boolean = false,
        timing: FixedSourceTiming? = null,
    ): Boolean = synchronized(lock) {
        if (controlPhone?.isReady() == true) {
            val streaming = controlPhone?.streamingCapable == true
            v2Ledger = if (streaming) VoiceSampleLedger() else null
            v2FixedQa = fixedQaSource
            val mode = if (streaming) STREAMING_MODE else null
            val started = controlPhone?.voiceStart(request, profile ?: "general", mode) == true
            if (!started) v2Ledger = null
            return started
        }
        val c = current ?: return false
        if (!inputEnabled || c.session == null || c.request != null || request in c.usedRequests ||
            c.usedRequests.size >= 1024 || request.length !in 1..128 ||
            (profile != null && profile.length !in 1..128) || (fixedQaSource && !c.streamingCapable)) return false
        c.fixedQaSource = fixedQaSource
        c.fixedQaTiming = timing.takeIf { c.streamingCapable }
        c.fixedQaLastDataAt = 0L
        c.fixedQaTimingNotices = 0
        val packet = JSONObject().put("type", "voice_start").put("request", request)
        if (profile != null) packet.put("profile", profile)
        c.voiceMode = if (c.streamingCapable) STREAMING_MODE else null
        if (c.voiceMode != null) packet.put("mode", c.voiceMode)
        c.usedRequests.add(request) // Never recycle a voice identity within this connection.
        c.request = request
        c.voiceStartDispatched = false
        c.voiceState = "starting"
        c.voiceSendDeadline = 0L
        c.voiceLedger = VoiceSampleLedger()
        c.voiceGeneration += 1
        c.voiceDeadline = SystemClock.elapsedRealtime() + 10000
        if (!enqueue(c, packet)) { c.request = null; c.voiceState = "idle"; return false }
        true
    }
    fun voiceData(request: String, pcm: ByteArray): Boolean = synchronized(lock) {
        val phone = controlPhone
        if (phone?.isReady() == true) {
            if (!inputEnabled) return false
            val ledger = v2Ledger
            if (ledger != null) {
                val identity = try {
                    ledger.append(pcm)
                } catch (_: IllegalArgumentException) {
                    phone.voiceCancel(request)
                    return false
                }
                return phone.voiceData(request, pcm, identity.sequence, identity.sampleOffset, identity.sampleCount)
            }
            return phone.voiceData(request, pcm)
        }
        val c = current ?: return false
        if (!inputEnabled || c.session == null || c.request != request || c.voiceState != "recording" ||
            pcm.isEmpty() || pcm.size > MAX_PCM || pcm.size % 2 != 0) return false
        val identity = try { c.voiceLedger?.append(pcm) ?: return false }
        catch (_: IllegalArgumentException) { voiceCancel(request); return false }
        val packet = JSONObject().put("type", "voice_data").put("request", request)
            .put("pcm", Base64.encodeToString(pcm, Base64.NO_WRAP))
        if (c.voiceMode == STREAMING_MODE) packet.put("frame_seq", identity.sequence)
            .put("sample_offset", identity.sampleOffset).put("sample_count", identity.sampleCount)
        val accepted = enqueue(c, packet)
        if (accepted) c.fixedQaTiming?.mark('Q', identity.sequence.toInt(), identity.sampleOffset.toInt(), System.nanoTime())
        accepted
    }
    fun voiceEnd(request: String, source: VoiceEndSummary? = null): Boolean = synchronized(lock) {
        val phone = controlPhone
        if (phone != null && phone.activeLink()?.voiceRequest == request) {
            if (!phone.isVoiceRecording(request)) return false
            val ledger = v2Ledger
            if (ledger != null) {
                val queued = try {
                    ledger.finish()
                } catch (_: IllegalArgumentException) {
                    phone.voiceCancel(request)
                    v2Ledger = null
                    return false
                }
                val expectedCutoff = if (v2FixedQa) FIXED_PCM_CUTOFF else "audio_timestamp"
                val emptyBeforeCapture = !v2FixedQa && source?.cutoffMethod == EMPTY_CAPTURE_CUTOFF &&
                    source.totalSamples == 0L
                if (source == null || !source.agreesWith(queued) ||
                    (source.cutoffMethod != expectedCutoff && !emptyBeforeCapture)
                ) {
                    phone.voiceCancel(request)
                    v2Ledger = null
                    return false
                }
                v2Ledger = null
                return phone.voiceEnd(request, source)
            }
            return phone.voiceEnd(request)
        }
        val c = current ?: return false
        if (!inputEnabled || c.session == null || c.request != request || c.voiceState != "recording") return false
        val queued = c.voiceLedger?.finish() ?: return false
        val expectedCutoff = if (c.fixedQaSource) FIXED_PCM_CUTOFF else "audio_timestamp"
        val emptyBeforeCapture = !c.fixedQaSource && source?.cutoffMethod == EMPTY_CAPTURE_CUTOFF &&
            source.totalSamples == 0L
        if ((source != null && !source.agreesWith(queued)) ||
            (c.voiceMode == STREAMING_MODE && source?.cutoffMethod != expectedCutoff && !emptyBeforeCapture)) {
            voiceCancel(request)
            return false
        }
        val packet = JSONObject().put("type", "voice_end").put("request", request)
        if (c.voiceMode == STREAMING_MODE) {
            val summary = requireNotNull(source)
            packet.put("frame_count", summary.frameCount).put("total_samples", summary.totalSamples)
                .put("pcm_sha256", summary.pcmSha256).put("source_cutoff_samples", summary.sourceCutoffSamples)
        }
        c.voiceState = "finishing"
        c.voiceDeadline = SystemClock.elapsedRealtime() + VOICE_FINISH_TIMEOUT_MS
        c.voiceSendDeadline = SystemClock.elapsedRealtime() + VOICE_SEND_TIMEOUT_MS
        // The sole RFCOMM writer is the DATA barrier: it writes every earlier queued frame
        // before this END. The capture callback enqueues END only after microphone release.
        enqueue(c, packet)
    }
    fun voiceCancel(request: String): Boolean = synchronized(lock) {
        if (controlPhone?.activeLink()?.voiceRequest == request) return controlPhone?.voiceCancel(request) == true
        val c = current ?: return false
        if (c.session == null || c.request != request || c.voiceState == "cancelling") return false
        c.voiceGeneration += 1
        if (!c.voiceStartDispatched) {
            c.queue.removePackets { it.optString("request") == request }
            c.request = null
            c.voiceState = "idle"
            message(c, JSONObject().put("type", "voice_error").put("request", request).put("code", "voice_cancelled"))
            return true
        }
        c.voiceState = "cancelling"
        c.voiceSendDeadline = 0L
        c.voiceDeadline = SystemClock.elapsedRealtime() + 10000
        c.queue.removePackets { it.optString("request") == request && it.optString("type") != "voice_start" }
        enqueue(c, JSONObject().put("type", "voice_cancel").put("request", request))
    }
    private fun write(out: OutputStream, packet: JSONObject, timing: FixedSourceTiming? = null) {
        val bytes = packet.toString().toByteArray(Charsets.UTF_8)
        require(bytes.size in MIN_FRAME..MAX_FRAME)
        // Submit the full frame in one RFCOMM write, without a separate four-byte packet.
        // The socket stream is unbuffered. Android's flush polls for its send queue to drain.
        val frame = ByteBuffer.allocate(Int.SIZE_BYTES + bytes.size).putInt(bytes.size).put(bytes)
        if (timing == null) {
            out.write(frame.array())
            return
        }
        val index = packet.getInt("frame_seq")
        val offset = packet.getInt("sample_offset")
        val started = System.nanoTime()
        timing.mark('B', index, offset, started)
        var written = false
        try {
            out.write(frame.array())
            written = true
        } finally {
            timing.mark(if (written) 'W' else 'F', index, offset, started, System.nanoTime())
        }
    }
    private fun read(input: DataInputStream): JSONObject {
        // Reject high-bit unsigned lengths before allocating; protocol cap is far below Int.MAX_VALUE.
        val length = input.readInt()
        require(length in MIN_FRAME..MAX_FRAME) { "invalid_frame_length" }
        val bytes = ByteArray(length)
        input.readFully(bytes)
        val text = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
        val tokener = JSONTokener(text)
        val packet = tokener.nextValue() as? JSONObject ?: error("object_required")
        require(tokener.nextClean() == '\u0000') { "trailing_frame_data" }
        require(packet.opt("v") == 1 && packet.opt("type") is String && packet.optString("type").isNotEmpty())
        return packet
    }
}
