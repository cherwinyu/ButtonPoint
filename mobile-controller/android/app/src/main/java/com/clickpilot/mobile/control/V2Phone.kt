package com.clickpilot.mobile.control

import com.clickpilot.mobile.MotionQueue
import com.clickpilot.mobile.VoiceEndSummary
import org.json.JSONObject
import java.io.InputStream
import java.io.OutputStream
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/**
 * One phone and one live link per computer. The writer assigns every wire seq.
 * Handoff proceeds only after the live peer confirms the previous grant was revoked.
 */
class V2Phone(
    private val coordinator: ControlCoordinator,
    private val acceptComputerRequests: Boolean = false,
) {
    private val voiceRequestPattern = Regex("[A-Za-z0-9_.-]{1,64}")
    private val links = LinkedHashMap<String, Link>()
    @Volatile private var inputEnabled = false
    @Volatile private var inputGeneration = 0
    private var touchSerial = 0L
    val streamingCapable: Boolean
        get() = activeLink()?.session?.voiceStreaming == true
    var onVoice: ((String, String, String, Int, String?, String?) -> Unit)? = null
    var onControlState: ((String, Int) -> Unit)? = null
    internal var onProfileMessage: ((String, Int, V2HostFrame) -> Unit)? = null
    var onReady: ((String, Int) -> Unit)? = null
    private val touches = ConcurrentHashMap<Long, TouchPermit>()
    var beforeHeartbeat: (() -> Unit)? = null
    var beforeCommit: (() -> Unit)? = null
    var beforePoll: (() -> Unit)? = null

    fun open(
        input: InputStream,
        output: OutputStream,
        hintedAddress: String,
        closeTransport: (() -> Unit)? = null,
    ): Link {
        val computer = requireNotNull(ComputerStore.computerId(hintedAddress)) { "computer" }
        val (link, replaced) = synchronized(links) {
            val next = Link(input, output, computer, coordinator.nextTransportGeneration(), closeTransport)
            next to links.put(computer, next)
        }
        replaced?.close()
        link.start()
        return link
    }

    fun closeAll() {
        val open = synchronized(links) { links.values.toList() }
        open.forEach { it.close() }
    }

    fun closeComputer(address: String) {
        val computer = ComputerStore.computerId(address) ?: return
        val link = synchronized(links) { links[computer] }
        link?.close()
    }

    fun linkFor(computerId: String): Link? = synchronized(links) {
        links[ComputerStore.computerId(computerId)]?.takeIf { it.session.readyFor(computerId) }
    }

    fun setInputEnabled(enabled: Boolean) {
        if (inputEnabled == enabled) return
        inputEnabled = enabled
        inputGeneration += 1
    }

    fun inputEnabled(): Boolean = inputEnabled

    fun activeLink(): Link? {
        val active = coordinator.snapshot().active ?: return null
        val link = linkFor(active.computerId) ?: return null
        if (link.generation != active.generation) return null
        return link
    }

    fun isReady(): Boolean {
        val link = activeLink() ?: return false
        val computer = link.session.computerId ?: return false
        return link.session.readyFor(computer)
    }

    fun sendAction(id: String, requireLiteral: Boolean = false): Boolean {
        val link = activeLink() ?: return false
        if (!inputEnabled || id.length !in 1..128) return false
        return link.offer(Outgoing.Action(id, if (requireLiteral) id else null))
    }

    fun beginTouch(): Long? = synchronized(links) {
        val link = activeLink() ?: return null
        val active = coordinator.snapshot().active ?: return null
        if (!inputEnabled) return null
        val token = ++touchSerial
        touches[token] = TouchPermit(active.computerId, link.generation, active.epoch, inputGeneration)
        return token
    }

    fun endTouch(token: Long) {
        endTouchpadGesture(token, canceled = false, segmentOnly = false)
    }

    fun endTouchpadGesture(token: Long, canceled: Boolean, segmentOnly: Boolean): Boolean {
        val permit = touches[token] ?: return false
        val link = linkFor(permit.computerId) ?: return false
        if (permit.generation != link.generation) return false
        if (!segmentOnly) touches.remove(token)
        if (canceled) link.clearQueuedMotion() else link.finishSegment()
        return true
    }

    fun cancelMotion() {
        val owned = touches.values.toList()
        touches.clear()
        owned.map { it.computerId }.distinct().forEach { computer ->
            linkFor(computer)?.clearQueuedMotion()
        }
    }

    fun move(dx: Int, dy: Int, token: Long): Boolean = offerMotion(MotionQueue.MotionKind.MOVE, dx, dy, token)

    fun scroll(dx: Int, dy: Int, token: Long): Boolean = offerMotion(MotionQueue.MotionKind.SCROLL, dx, dy, token)

    fun voiceRequestLimitReached(): Boolean = synchronized(links) {
        activeLink()?.usedVoiceRequests?.size?.let { it >= 1024 } == true
    }

    fun voiceStart(request: String, profile: String = "general", mode: String? = null): Boolean = synchronized(links) {
        val link = activeLink() ?: return false
        if (!inputEnabled || !voiceRequestPattern.matches(request) || link.voiceRequest != null) return false
        if (request in link.usedVoiceRequests) return false
        if (link.usedVoiceRequests.size >= 1024) {
            onVoice?.invoke("voice_error", request, link.hintedAddress, link.generation, null, "voice_request_limit")
            return false
        }
        val negotiated = mode ?: if (streamingCapable) "streaming_v2" else null
        if (!link.offer(Outgoing.Voice("voice_start", request, null, profile, negotiated))) return false
        link.usedVoiceRequests.add(request)
        link.voiceRequest = request
        link.voiceMode = negotiated
        link.voiceState = "starting"
        true
    }

    fun voiceData(
        request: String,
        pcm: ByteArray,
        frameSeq: Long = -1,
        sampleOffset: Long = -1,
        sampleCount: Int = -1,
    ): Boolean {
        val link = activeLink() ?: return false
        if (!inputEnabled || link.voiceRequest != request || link.voiceState != "recording") return false
        if (pcm.size !in 2..1920 || pcm.size % 2 != 0) return false
        val metadata = if (frameSeq < 0) emptyList() else listOf(
            "frame_seq" to frameSeq.toString(),
            "sample_offset" to sampleOffset.toString(),
            "sample_count" to sampleCount.toString(),
        )
        return link.offer(Outgoing.Voice(
            "voice_data", request, Base64.getEncoder().encodeToString(pcm), null, metadata = metadata,
        ))
    }

    fun voiceEnd(request: String, summary: VoiceEndSummary? = null): Boolean =
        finishVoice(request, "voice_end", summary)

    fun isVoiceRecording(request: String): Boolean {
        val link = activeLink() ?: return false
        return link.voiceRequest == request && link.voiceState == "recording"
    }

    fun voiceCancel(request: String): Boolean = finishVoice(request, "voice_cancel")

    fun profileGeneration(computerId: String): Int? = synchronized(links) {
        linkFor(computerId)?.takeIf { it.session.configProfile }?.generation
    }

    fun configGet(computerId: String, generation: Int): Boolean = synchronized(links) {
        val link = profileLink(computerId, generation) ?: return false
        link.session.enqueuePending("config_get")
        true
    }

    fun configUpdate(computerId: String, generation: Int, revision: Int, bindings: JSONObject): Boolean = synchronized(links) {
        if (revision < 0) return false
        val link = profileLink(computerId, generation) ?: return false
        val encoded = bindings.toString()
        if (encoded.toByteArray(Charsets.UTF_8).size > V2HostFrame.MAX_FRAME - 256) return false
        link.session.enqueuePending("config_update", "revision" to revision.toString(), "bindings" to encoded)
        true
    }

    private fun profileLink(computerId: String, generation: Int): Link? =
        linkFor(computerId)?.takeIf { it.generation == generation && it.session.configProfile }

    fun respondToOffer(offer: ControlCoordinator.IncomingOffer, accept: Boolean): Boolean = synchronized(links) {
        val link = links[offer.computerId]?.takeIf { it.generation == offer.generation } ?: return false
        link.respondToOffer(offer, accept)
    }

    fun cancelRequest(): Boolean {
        if (coordinator.incomingOffer() != null) return false
        val request = coordinator.snapshot().requestId ?: return false
        val computer = coordinator.snapshot().targetComputerId ?: return false
        val link = linkFor(computer) ?: return false
        link.session.enqueuePending(
            "control_decision",
            "requestId" to quote(request),
            "decision" to quote("cancel"),
        )
        coordinator.decide("cancel")
        return true
    }

    private fun finishVoice(request: String, type: String, summary: VoiceEndSummary? = null): Boolean {
        val link = activeLink() ?: return false
        if (link.voiceRequest != request || link.voiceState == "idle") return false
        link.voiceState = if (type == "voice_cancel") "cancelling" else "finishing"
        val metadata = if (summary == null) emptyList() else listOf(
            "frame_count" to summary.frameCount.toString(),
            "total_samples" to summary.totalSamples.toString(),
            "source_cutoff_samples" to summary.sourceCutoffSamples.toString(),
            "pcm_sha256" to quote(summary.pcmSha256),
        )
        val offered = link.offer(Outgoing.Voice(type, request, null, null, metadata = metadata))
        if (offered) link.voiceRequest = null
        return offered
    }

    private fun offerMotion(kind: MotionQueue.MotionKind, dx: Int, dy: Int, token: Long): Boolean {
        val permit = touches[token] ?: return false
        val link = activeLink() ?: return false
        val active = coordinator.snapshot().active ?: return false
        if (
            !inputEnabled || permit.inputGeneration != inputGeneration ||
            permit.computerId != active.computerId || permit.generation != active.generation ||
            permit.epoch != active.epoch || link.generation != permit.generation
        ) return false
        val offered = link.offerMotion(kind, dx, dy)
        if (offered) link.session.wakeWriter()
        return offered
    }

    private data class TouchPermit(
        val computerId: String,
        val generation: Int,
        val epoch: Int,
        val inputGeneration: Int,
    )

    private data class PendingRevocation(val transaction: ControlCoordinator.Revocation, val wireConnection: String)

    private fun quote(value: String): String = "\"$value\""

    sealed class Outgoing {
        data class Action(val id: String, val expected: String? = null) : Outgoing()
        data class Motion(val kind: String, val dx: Int, val dy: Int) : Outgoing()
        data class Voice(
            val type: String,
            val request: String,
            val pcm: String?,
            val profile: String?,
            val mode: String? = null,
            val metadata: List<Pair<String, String>> = emptyList(),
        ) : Outgoing()
    }

    inner class Link(
        private val input: InputStream,
        private val output: OutputStream,
        val hintedAddress: String,
        val generation: Int,
        private val closeTransport: (() -> Unit)?,
    ) {
        val session = V2ControlSession(acceptComputerRequests)
        private val seenOffers = mutableSetOf<String>()
        private val revocations = mutableMapOf<String, PendingRevocation>()
        private val gate = GenerationGate(MotionQueue<Outgoing>(8)) { identity -> live(identity) }
        @Volatile private var running = true
        @Volatile internal var denialCode: String? = null
            private set
        private var inboundSeq = 0L
        @Volatile var connectionId: String = ""
            private set
        internal val usedVoiceRequests = mutableSetOf<String>()
        var voiceRequest: String? = null
        var voiceMode: String? = null
        var voiceState: String = "idle"

        fun finishSegment() {
            gate.queue.endTouchpadGesture()
        }

        fun clearQueuedMotion() {
            gate.queue.clearMotion()
        }

        fun offerMotion(kind: MotionQueue.MotionKind, dx: Int, dy: Int): Boolean {
            val active = coordinator.snapshot().active ?: return false
            if (!isCurrent() || active.generation != generation) return false
            return gate.offerMotion(
                kind, dx, dy,
                GenerationGate.WriteIdentity(active.computerId, generation, active.epoch),
                inputGeneration,
            )
        }
        private val ready = Object()

        internal fun start() {
            Thread({ writeLoop() }, "buttonpoint-v2-write-$generation").start()
            Thread({ readLoop() }, "buttonpoint-v2-read-$generation").start()
        }

        fun awaitReady(timeoutMs: Long): Boolean = synchronized(ready) {
            val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
            while (running && !session.readyFor(hintedAddress)) {
                val left = deadline - System.nanoTime()
                if (left <= 0) return false
                TimeUnit.NANOSECONDS.timedWait(ready, left)
            }
            running && session.readyFor(hintedAddress)
        }

        fun requestFromSnapshot(): String? = synchronized(links) {
            if (isCurrent()) session.requestFromSnapshot(coordinator) else null
        }

        fun offer(packet: Outgoing): Boolean {
            val active = coordinator.snapshot().active ?: return false
            if (!isCurrent() || active.computerId != session.computerId || active.generation != generation) return false
            val offered = gate.offer(
                packet,
                GenerationGate.WriteIdentity(active.computerId, generation, active.epoch),
                inputGeneration,
            )
            if (offered) session.wakeWriter()
            return offered
        }

        fun close() {
            val removed = synchronized(links) {
                if (!running) return
                running = false
                val ownsLink = links[hintedAddress] === this
                if (ownsLink) {
                    links.remove(hintedAddress)
                    coordinator.disconnectTransport(hintedAddress, generation)
                }
                touches.entries.removeIf { it.value.generation == generation }
                revocations.clear()
                gate.queue.clear()
                session.markClosed()
                ownsLink
            }
            if (removed) runCatching { onControlState?.invoke(hintedAddress, generation) }
            synchronized(ready) { ready.notifyAll() }
            if (closeTransport != null) {
                runCatching(closeTransport)
            } else {
                runCatching { input.close() }
                runCatching { output.close() }
            }
        }

        private fun isCurrent(): Boolean = synchronized(links) {
            running && links[hintedAddress] === this
        }

        private fun live(identity: GenerationGate.WriteIdentity): Boolean {
            if (!isCurrent() || identity.connectionGeneration != generation) return false
            val active = coordinator.snapshot().active ?: return false
            return active.computerId == identity.computerId &&
                active.generation == generation &&
                active.epoch == identity.epoch
        }

        private fun readLoop() {
            try {
                while (isCurrent()) {
                    val raw = session.readFrame(input)
                    val frame = V2HostFrame.decode(raw)
                    synchronized(links) {
                        if (!isCurrent()) return
                        val token = session.session
                        if (token == null) {
                            if (frame.type == "denied") {
                                frame.handshake()
                                // Keep only known, validated reasons on this transport generation.
                                denialCode = when (val code = frame.text("code")) {
                                    "unauthorized", "capacity_exceeded", "capability_insufficient" -> code
                                    else -> null
                                }
                                return
                            }
                            session.acceptReady(raw, frame, coordinator, hintedAddress, "phone-$generation", generation)
                            session.readyFrame?.let { onReady?.invoke(it, generation) }
                            synchronized(ready) { ready.notifyAll() }
                        } else {
                            frame.established(token, inboundSeq + 1)
                            inboundSeq += 1
                            acceptFrame(frame)
                        }
                    }
                }
            } catch (_: Exception) {
                // EOF and invalid frames end this generation.
            } finally {
                close()
            }
        }

        internal fun respondToOffer(offer: ControlCoordinator.IncomingOffer, accept: Boolean): Boolean {
            if (!isCurrent() || !session.readyFor(offer.computerId)) return false
            val decision = coordinator.respondToOffer(offer, accept) ?: return false
            sendOfferDecision(offer.requestId, decision)
            return true
        }

        private fun receiveOffer(frame: V2HostFrame) {
            if (!acceptComputerRequests) return
            val request = frame.text("requestId", 36)
            if (request in seenOffers) return
            require(seenOffers.size < 4096) { "control_offer_limit" }
            seenOffers.add(request)
            val offer = coordinator.receiveOffer(hintedAddress, generation, request)
            if (offer == null) {
                sendOfferDecision(request, "reject")
            } else if (offer.previous == null || offer.previous.computerId == hintedAddress) {
                respondToOffer(offer, accept = true)
            }
        }

        private fun sendOfferDecision(request: String, decision: String) {
            session.enqueuePending("control_decision", "requestId" to quote(request), "decision" to quote(decision))
        }

        private fun acceptFrame(frame: V2HostFrame) {
            val type = frame.type
            if (type == "control_request") receiveOffer(frame)
            if (type == "profile" || type == "error") onProfileMessage?.invoke(hintedAddress, generation, frame)
            if (type == "snapshot") {
                if (frame.flag("active")) connectionId = frame.text("connectionId")
                if (session.updateCapabilities(frame)) {
                    session.readyFrame?.let { onReady?.invoke(it, generation) }
                }
            }
            if (type == "voice_ready" || type == "voice_done" || type == "voice_error") {
                val request = frame.text("request", 64)
                if (type == "voice_ready" && request == voiceRequest) voiceState = "recording"
                if (type != "voice_ready" && request == voiceRequest) {
                    voiceState = "idle"
                    voiceRequest = null
                }
                val computer = session.computerId ?: hintedAddress
                onVoice?.invoke(type, request, computer, generation, frame.optionalText("mode"), frame.optionalText("code"))
            }
            if (type == "control_commit" && frame.text("computerId", 12) != hintedAddress) return
            if (type == "control_ready") {
                val request = frame.text("requestId", 36)
                val epoch = frame.int("controlEpoch")
                if (!coordinator.expectsComputerReady(request, epoch, hintedAddress)) return
            }
            session.applyHost(frame, coordinator)
            // A replacement connection can replay the current grant independently of any pending request.
            if (type == "control_result" && frame.text("result") == "committed" && frame.flag("active")) {
                val epoch = frame.int("controlEpoch")
                val computer = session.computerId
                if (computer != null && epoch > 0) {
                    coordinator.adoptConnection(computer, epoch, generation)
                    val active = coordinator.snapshot().active
                    if (active?.computerId == computer && active.generation == generation && active.epoch == epoch) {
                        publishReady()
                    }
                }
            }
            if (type == "control_ready") maybeRevokeOrReady(frame.int("controlEpoch"))
            if (type == "control_revoke") answerRevoke(frame)
            if (type == "control_revoke_ack") noteAck(frame)
            if (type == "snapshot" || type.startsWith("control_")) {
                onControlState?.invoke(hintedAddress, generation)
            }
        }

        private fun maybeRevokeOrReady(epoch: Int) {
            val view = coordinator.snapshot()
            val request = view.requestId ?: return
            if (view.phase != ControlCoordinator.Phase.COMMITTING && view.phase != ControlCoordinator.Phase.COMMITTED) return
            val active = view.active
            if (active != null && active.computerId != session.computerId) {
                val old = links[active.computerId] ?: return
                old.requestRevocation(
                    ControlCoordinator.Revocation(request, active, hintedAddress, generation, epoch),
                )
                return
            }
            // An obsolete ACK may have retired the old owner while this
            // request still lacks its own revocation acknowledgement.
            if (!coordinator.canSendLocalReady(request, epoch, hintedAddress, generation)) return
            session.enqueuePending(
                "control_ready",
                "requestId" to quote(request),
                "controlEpoch" to epoch.toString(),
            )
            coordinator.markLocalReady()
            publishReady()
        }

        private fun requestRevocation(transaction: ControlCoordinator.Revocation) {
            val owner = transaction.owner
            if (!isCurrent() || generation != owner.generation || connectionId.isEmpty()) return
            revocations.entries.removeIf { it.value.transaction.owner != owner }
            // Keep outstanding requests for this grant even after a target disappears.
            // At the limit, leave the new handoff to time out without dropping older evidence.
            if (transaction.requestId in revocations || revocations.size >= MAX_PENDING_REVOKES) return
            revocations[transaction.requestId] = PendingRevocation(transaction, connectionId)
            session.enqueuePending(
                "control_revoke",
                "requestId" to quote(transaction.requestId),
                "controlEpoch" to owner.epoch.toString(),
                "connectionId" to quote(connectionId),
                "computerId" to quote(owner.computerId),
            )
        }

        private fun answerRevoke(frame: V2HostFrame) {
            val request = frame.text("requestId", 36)
            val epoch = frame.int("controlEpoch")
            val connection = frame.text("connectionId")
            val computer = frame.text("computerId", 12)
            val matched = computer == session.computerId && connection.isNotEmpty() && connection == connectionId &&
                coordinator.revokeControl(computer, generation, epoch)
            session.enqueuePending(
                "control_revoke_ack",
                "requestId" to quote(request),
                "controlEpoch" to epoch.toString(),
                "connectionId" to quote(connection),
                "computerId" to quote(computer),
                "invalidated" to matched.toString(),
            )
        }

        private fun noteAck(frame: V2HostFrame) {
            val request = frame.text("requestId", 36)
            val pending = revocations[request] ?: return
            val transaction = pending.transaction
            val owner = transaction.owner
            if (frame.text("computerId", 12) != owner.computerId || generation != owner.generation ||
                frame.int("controlEpoch") != owner.epoch || frame.text("connectionId") != pending.wireConnection ||
                connectionId != pending.wireConnection) return
            revocations.remove(request)
            val result = coordinator.noteRevokeAck(transaction, frame.flag("invalidated"))
            if (result == ControlCoordinator.RevokeAck.RETIRED || result == ControlCoordinator.RevokeAck.PROCEED) {
                touches.entries.removeIf { it.value.generation == generation && it.value.epoch == owner.epoch }
                gate.queue.clear()
                voiceRequest = null
                voiceMode = null
                voiceState = "idle"
            }
            val next = links[transaction.targetComputerId]?.takeIf { it.generation == transaction.targetGeneration }
                ?: return
            when (result) {
                ControlCoordinator.RevokeAck.CANCEL -> next.session.enqueuePending(
                    "control_decision",
                    "requestId" to quote(request),
                    "decision" to quote("cancel"),
                )
                ControlCoordinator.RevokeAck.PROCEED -> {
                    next.session.enqueuePending(
                        "control_ready",
                        "requestId" to quote(request),
                        "controlEpoch" to transaction.targetEpoch.toString(),
                    )
                    coordinator.markLocalReady()
                    next.publishReady()
                }
                ControlCoordinator.RevokeAck.IGNORED, ControlCoordinator.RevokeAck.RETIRED -> Unit
            }
        }

        private fun publishReady() {
            val frame = session.readyFrame ?: return
            val computer = session.computerId ?: return
            val active = coordinator.snapshot().active ?: return
            if (active.computerId != computer || active.generation != generation) return
            onReady?.invoke(frame, generation)
        }

        private fun writeLoop() {
            try {
                if (!isCurrent()) return
                session.writeFrame(output, session.hello())
                while (isCurrent()) {
                    val control = session.awaitPending(100)
                    if (!isCurrent()) return
                    if (control.isNotEmpty()) {
                        control.forEach {
                            if (!isCurrent()) return
                            session.writeFrame(output, session.stamp(it))
                        }
                        continue
                    }
                    beforePoll?.invoke()
                    val entry = gate.poll()
                    if (entry != null) {
                        beforeCommit?.invoke()
                        val cleanup = isCleanup(entry)
                        val savedGeneration = savedInputGeneration(entry)
                        val allowed = gate.heldLive() && isCurrent() &&
                            (cleanup || (inputEnabled && (savedGeneration < 0 || savedGeneration == inputGeneration)))
                        val resolved = gate.consumeHeld { kind, dx, dy -> Outgoing.Motion(kind.packetType, dx, dy) }
                        if (allowed && resolved != null) {
                            val pending = if (entry is MotionQueue.Entry.Motion) pendingMotion(entry) else pendingFor(resolved)
                            session.writeFrame(output, session.stamp(pending))
                        }
                        continue
                    }
                    beforeHeartbeat?.let { hook ->
                        beforeHeartbeat = null
                        hook()
                    }
                    val late = session.takePending()
                    late.forEach {
                        if (!isCurrent()) {
                            return
                        }
                        session.writeFrame(output, session.stamp(it))
                    }
                    if (session.session != null && isCurrent()) {
                        session.writeFrame(output, session.stamp(V2ControlSession.Pending("ping", emptyList())))
                    }
                }
            } catch (_: Exception) {
                // A write failure cannot leave a live reader on the same transport.
            } finally {
                close()
            }
        }

        private fun isCleanup(entry: MotionQueue.Entry<*>): Boolean {
            val voice = (entry as? MotionQueue.Entry.Packet)?.value as? Outgoing.Voice ?: return false
            return voice.type == "voice_cancel" || voice.type == "voice_end"
        }

        private fun savedInputGeneration(entry: MotionQueue.Entry<*>): Int = when (entry) {
            is MotionQueue.Entry.Packet -> entry.inputGeneration
            is MotionQueue.Entry.Motion -> entry.inputGeneration
        }

        private fun pendingFor(packet: Outgoing): V2ControlSession.Pending {
            val epoch = coordinator.snapshot().active?.epoch ?: 0
            val epochField = "controlEpoch" to epoch.toString()
            return when (packet) {
                is Outgoing.Action -> V2ControlSession.Pending(
                    "action",
                    buildList {
                        add("id" to quote(packet.id))
                        packet.expected?.let { add("expected" to quote(it)) }
                        add(epochField)
                    },
                )
                is Outgoing.Motion -> V2ControlSession.Pending(
                    packet.kind,
                    listOf("dx" to packet.dx.toString(), "dy" to packet.dy.toString(), epochField),
                )
                is Outgoing.Voice -> {
                    val fields = mutableListOf("request" to quote(packet.request), epochField)
                    if (packet.type == "voice_start") {
                        fields += "profile" to quote(packet.profile ?: "general")
                        if (packet.mode != null) fields += "mode" to quote(packet.mode)
                    }
                    if (packet.pcm != null) fields += "pcm" to quote(packet.pcm)
                    fields += packet.metadata
                    V2ControlSession.Pending(packet.type, fields)
                }
            }
        }

        private fun pendingMotion(entry: MotionQueue.Entry.Motion): V2ControlSession.Pending {
            val epoch = (entry.controlIdentity as? GenerationGate.WriteIdentity)?.epoch
                ?: coordinator.snapshot().active?.epoch ?: 0
            return V2ControlSession.Pending(
                entry.kind.packetType,
                listOf("dx" to entry.dx.toString(), "dy" to entry.dy.toString(), "controlEpoch" to epoch.toString()),
            )
        }
    }

    private companion object {
        const val MAX_PENDING_REVOKES = 64
    }
}
