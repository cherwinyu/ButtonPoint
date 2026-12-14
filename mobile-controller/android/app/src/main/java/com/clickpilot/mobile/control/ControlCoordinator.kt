package com.clickpilot.mobile.control

import java.util.UUID

/**
 * One phone, many standby computers, one active target.
 * Choosing a computer records a transaction. The previous target stays until both sides are ready.
 */
class ControlCoordinator(private val clock: () -> Long) {
    enum class Phase {
        IDLE, AWAITING, PROCEEDING, COMMITTING, COMMITTED,
        REJECTED, CANCELLED, EXPIRED, FAILED, SUPERSEDED,
    }

    data class Link(val computerId: String, val connectionId: String, val generation: Int)
    data class Active(val computerId: String, val epoch: Int, val generation: Int, val connectionId: String)
    internal data class Revocation(
        val requestId: String,
        val owner: Active,
        val targetComputerId: String,
        val targetGeneration: Int,
        val targetEpoch: Int,
    )
    internal enum class RevokeAck { IGNORED, RETIRED, PROCEED, CANCEL }
    data class IncomingOffer(
        val requestId: String,
        val computerId: String,
        val generation: Int,
        val previous: Active?,
        val deadlineAt: Long,
    )
    data class Snapshot(
        val phase: Phase,
        val requestId: String?,
        val active: Active?,
        val targetComputerId: String?,
        val previousComputerId: String?,
        val code: String?,
        val deadlineAt: Long?,
    )

    private val links = linkedMapOf<String, Link>()
    private var transportGeneration = 0
    @Volatile private var active: Active? = null
    private var viewed: String? = null
    @Volatile private var phase = Phase.IDLE
    @Volatile private var requestId: String? = null
    private var target: String? = null
    private var previous: String? = null
    private var pendingEpoch: Int? = null
    private var phoneReady = false
    private var computerReady = false
    private var code: String? = null
    private var deadlineAt: Long? = null
    private var incomingOffer: IncomingOffer? = null
    private var boundGeneration: Int? = null
    private var boundConnection: String? = null
    private var revokeRequired = false
    private var revokeSatisfied = true
    var activeGeneration: Int = 0
        private set

    @Synchronized internal fun nextTransportGeneration(): Int = ++transportGeneration

    @Synchronized
    fun install(records: List<ComputerStore.Computer>, viewedAddress: String?) {
        val installedIds = records.mapNotNull { ComputerStore.computerId(it.address) }.toSet()
        viewed = viewedAddress?.let(ComputerStore::computerId)?.takeIf { it in installedIds }
        val current = active ?: return
        if (ComputerStore.computerId(current.computerId) !in installedIds) {
            active = null
            if (phase == Phase.COMMITTED) phase = Phase.IDLE
        }
    }

    @Synchronized
    fun connect(computerId: String, connectionId: String, generation: Int) {
        val previous = links[computerId]
        require(previous == null || previous.generation <= generation) { "stale_connection" }
        links[computerId] = Link(computerId, connectionId, generation)
        transportGeneration = maxOf(transportGeneration, generation)
        if (
            previous != null && previous.generation != generation &&
            boundGeneration == previous.generation && target == computerId &&
            phase in setOf(Phase.AWAITING, Phase.PROCEEDING, Phase.COMMITTING)
        ) {
            phase = Phase.FAILED
            code = "state_changed"
            pendingEpoch = null
            incomingOffer = null
        }
    }

    @Synchronized
    internal fun revokeControl(computerId: String, generation: Int, epoch: Int): Boolean {
        val owner = active ?: return false
        val link = links[computerId] ?: return false
        if (owner.computerId != computerId || owner.generation != generation || owner.epoch != epoch ||
            link.generation != generation || owner.connectionId != link.connectionId) return false
        active = null
        if (phase == Phase.COMMITTED) {
            phase = Phase.IDLE
            pendingEpoch = null
        }
        return true
    }

    @Synchronized
    fun disconnect(computerId: String, generation: Int) {
        if (links[computerId]?.generation == generation) {
            disconnectTransport(computerId, generation)
        }
    }

    // Called by the transport owner when the latest attempt ends. An unready
    // replacement may still have an older registered generation to release.
    @Synchronized
    internal fun disconnectTransport(computerId: String, throughGeneration: Int) {
        val link = links[computerId]
        if (link != null && link.generation > throughGeneration) return
        links.remove(computerId)
        val current = active
        if (current?.computerId == computerId && current.generation <= throughGeneration) {
            active = null
            if (phase == Phase.COMMITTED) phase = Phase.IDLE
        }
        val boundHere = target == computerId && boundGeneration?.let { it <= throughGeneration } == true
        if (boundHere && phase in setOf(Phase.AWAITING, Phase.PROCEEDING, Phase.COMMITTING)) {
            phase = Phase.FAILED
            code = "peer_unreachable"
            pendingEpoch = null
            incomingOffer = null
        }
    }

    @Synchronized
    fun view(computerId: String) {
        viewed = computerId
    }

    @Synchronized
    fun request(computerId: String, seenState: String, now: Long = clock()): Snapshot {
        if (incomingOffer != null) return snapshot()
        val link = links[computerId]
        if (link == null) {
            code = "peer_unreachable"
            return snapshot()
        }
        boundGeneration = link.generation
        boundConnection = link.connectionId
        if (seenState == "self" && active?.computerId == computerId) {
            phase = Phase.COMMITTED
            return snapshot()
        }
        beginRequest(link, UUID.randomUUID().toString(), if (seenState == "idle") null else now + OFFER_TIMEOUT_MS)
        return snapshot()
    }

    @Synchronized
    internal fun receiveOffer(computerId: String, generation: Int, request: String, now: Long = clock()): IncomingOffer? {
        val link = links[computerId]?.takeIf { it.generation == generation } ?: return null
        tick(now)
        if (phase in setOf(Phase.AWAITING, Phase.PROCEEDING, Phase.COMMITTING)) return null
        val offer = IncomingOffer(request, computerId, generation, active, now + OFFER_TIMEOUT_MS)
        beginRequest(link, request, offer.deadlineAt)
        incomingOffer = offer
        return offer
    }

    @Synchronized
    internal fun incomingOffer(): IncomingOffer? = incomingOffer

    @Synchronized
    internal fun respondToOffer(offer: IncomingOffer, accept: Boolean, now: Long = clock()): String? {
        if (incomingOffer != offer || phase != Phase.AWAITING) return null
        if (now >= offer.deadlineAt) {
            expire(now)
            return null
        }
        val link = links[offer.computerId] ?: return null
        if (link.generation != offer.generation || link.connectionId != boundConnection) return null
        incomingOffer = null
        deadlineAt = null
        if (active != offer.previous) {
            phase = Phase.FAILED
            code = "state_changed"
            return "reject"
        }
        phase = if (accept) Phase.PROCEEDING else Phase.REJECTED
        return if (accept) "accept" else "reject"
    }

    private fun beginRequest(link: Link, request: String, deadline: Long?) {
        boundGeneration = link.generation
        boundConnection = link.connectionId
        val previousComputer = active?.computerId?.takeIf { it != link.computerId }
        revokeRequired = previousComputer != null
        revokeSatisfied = !revokeRequired
        previous = previousComputer
        target = link.computerId
        requestId = request
        phoneReady = false
        computerReady = false
        pendingEpoch = null
        code = null
        deadlineAt = deadline
        phase = if (deadline == null) Phase.PROCEEDING else Phase.AWAITING
    }

    @Synchronized
    fun decide(decision: String, now: Long = clock()): Snapshot {
        if (phase != Phase.AWAITING || requestId == null || incomingOffer != null) return snapshot()
        if (deadlineAt != null && now >= deadlineAt!!) return expire(now)
        phase = when (decision) {
            "reject" -> Phase.REJECTED
            "cancel" -> Phase.CANCELLED
            else -> return snapshot()
        }
        deadlineAt = null
        return snapshot()
    }

    @Synchronized
    fun receiveCommit(request: String, epoch: Int, computerId: String): Snapshot {
        val link = links[computerId]
        if (request != requestId || computerId != target || epoch <= 0 || incomingOffer != null) return snapshot()
        if (link == null || link.generation != boundGeneration || link.connectionId != boundConnection) {
            phase = Phase.FAILED
            code = "state_changed"
            return snapshot()
        }
        if (phase != Phase.PROCEEDING && phase != Phase.AWAITING) return snapshot()
        pendingEpoch = epoch
        phase = Phase.COMMITTING
        active?.let { previous = it.computerId }
        return snapshot()
    }

    @Synchronized
    fun markLocalReady(): Snapshot {
        if (phase != Phase.COMMITTING) return snapshot()
        phoneReady = true
        return activateIfBothReady()
    }

    @Synchronized
    internal fun expectsComputerReady(request: String, epoch: Int, computerId: String): Boolean =
        request == requestId && epoch == pendingEpoch && computerId == target && phase == Phase.COMMITTING

    @Synchronized
    internal fun canSendLocalReady(request: String, epoch: Int, computerId: String, generation: Int): Boolean =
        expectsComputerReady(request, epoch, computerId) && boundGeneration == generation &&
            (!revokeRequired || revokeSatisfied)

    @Synchronized
    fun receiveComputerReady(request: String, epoch: Int): Snapshot {
        if (request != requestId || epoch != pendingEpoch || phase != Phase.COMMITTING) return snapshot()
        computerReady = true
        return activateIfBothReady()
    }

    @Synchronized
    internal fun receiveResult(
        computerId: String,
        generation: Int,
        request: String,
        result: String,
        resultCode: String?,
    ): Snapshot {
        val link = links[computerId]
        if (request != requestId || computerId != target || generation != boundGeneration ||
            link == null || link.generation != generation || link.connectionId != boundConnection) return snapshot()
        if (phase == Phase.COMMITTED && result != "committed") return snapshot()
        phase = when (result) {
            "rejected" -> Phase.REJECTED
            "cancelled" -> Phase.CANCELLED
            "expired" -> Phase.EXPIRED
            "failed" -> Phase.FAILED
            "superseded" -> Phase.SUPERSEDED
            "committed" -> phase
            else -> phase
        }
        code = resultCode
        if (result != "committed") {
            deadlineAt = null
            pendingEpoch = null
            incomingOffer = null
        }
        return snapshot()
    }

    @Synchronized
    fun tick(now: Long = clock()): Snapshot {
        val deadline = deadlineAt ?: return snapshot()
        if (phase == Phase.AWAITING && now >= deadline) return expire(now)
        return snapshot()
    }

    @Synchronized
    fun admit(computerId: String, generation: Int, epoch: Int): Boolean {
        val current = active ?: return false
        val link = links[computerId] ?: return false
        return current.computerId == computerId &&
            current.generation == generation &&
            link.generation == generation &&
            current.epoch == epoch &&
            epoch > 0
    }

    @Synchronized
    fun snapshot(): Snapshot = Snapshot(phase, requestId, active, target, previous, code, deadlineAt)

    private fun expire(now: Long): Snapshot {
        phase = Phase.EXPIRED
        code = "request_expired"
        deadlineAt = null
        incomingOffer = null
        return snapshot()
    }

    @Synchronized
    fun adoptConnection(computerId: String, epoch: Int, generation: Int): Snapshot {
        val current = active ?: return snapshot()
        if (current.computerId == computerId && current.epoch == epoch && epoch > 0) {
            val link = links[computerId]?.takeIf { it.generation == generation } ?: return snapshot()
            active = current.copy(generation = generation, connectionId = link.connectionId)
            if (phase !in setOf(Phase.AWAITING, Phase.PROCEEDING, Phase.COMMITTING)) phase = Phase.COMMITTED
        }
        return snapshot()
    }

    @Synchronized
    internal fun noteRevokeAck(revocation: Revocation, invalidated: Boolean): RevokeAck {
        val continuing = expectsComputerReady(revocation.requestId, revocation.targetEpoch, revocation.targetComputerId) &&
            boundGeneration == revocation.targetGeneration
        if (!invalidated) {
            if (!continuing) return RevokeAck.IGNORED
            phase = Phase.FAILED
            code = "handoff_failed"
            pendingEpoch = null
            return RevokeAck.CANCEL
        }
        val owner = revocation.owner
        if (active != owner || !revokeControl(owner.computerId, owner.generation, owner.epoch)) return RevokeAck.IGNORED
        if (!continuing) return RevokeAck.RETIRED
        revokeSatisfied = true
        activateIfBothReady()
        return RevokeAck.PROCEED
    }

    private fun activateIfBothReady(): Snapshot {
        if (revokeRequired && !revokeSatisfied) return snapshot()
        if (!phoneReady || !computerReady) return snapshot()
        val epoch = pendingEpoch ?: return snapshot()
        val computerId = target ?: return snapshot()
        val link = links[computerId] ?: return snapshot()
        activeGeneration += 1
        active = Active(computerId, epoch, link.generation, link.connectionId)
        phase = Phase.COMMITTED
        code = null
        deadlineAt = null
        return snapshot()
    }

    private companion object {
        const val OFFER_TIMEOUT_MS = 20_000L
    }
}
