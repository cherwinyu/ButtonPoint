package com.clickpilot.mobile.control

import com.clickpilot.mobile.MotionQueue
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ControlCoordinatorTest {
    @Test fun rebindingSavedComputersRetainsOnlyTheSameServiceGrant() {
        val wireId = "AABBCCDDEE01"
        val savedAddress = "AA:BB:CC:DD:EE:01"
        val standbyAddress = "AA:BB:CC:DD:EE:02"
        val saved = ComputerStore.add(ComputerStore.add(emptyList(), savedAddress, "Desk"), standbyAddress, "Standby")
        val service = ControlCoordinator { 0L }
        service.install(saved, savedAddress)
        service.connect(wireId, "socket", 1)
        val request = service.request(wireId, "idle").requestId!!
        service.receiveCommit(request, 7, wireId)
        service.markLocalReady()
        val granted = service.receiveComputerReady(request, 7).active

        val restored = ComputerStore.read(ComputerStore.save(saved))
        service.install(restored, standbyAddress)
        service.install(restored, standbyAddress)
        assertEquals(granted, service.snapshot().active)
        assertEquals(ControlCoordinator.Phase.COMMITTED, service.snapshot().phase)
        assertTrue(service.admit(wireId, 1, 7))

        val restarted = ControlCoordinator { 0L }
        restarted.install(restored, savedAddress)
        restarted.connect(wireId, "new socket", 1)
        assertNull(restarted.snapshot().active)
        assertFalse(restarted.admit(wireId, 1, 7))

        service.install(restored.filterNot { it.address == savedAddress }, standbyAddress)
        assertNull(service.snapshot().active)
        assertEquals(ControlCoordinator.Phase.IDLE, service.snapshot().phase)
        assertFalse(service.admit(wireId, 1, 7))
    }

    @Test fun incomingOfferCannotCommitBeforeApprovalOrAtItsExactDeadline() {
        val now = longArrayOf(100L)
        val coordinator = ControlCoordinator { now[0] }
        val left = "010101010101"
        val right = "020202020202"
        coordinator.connect(left, "left", 1)
        coordinator.connect(right, "right", 2)
        val initial = coordinator.request(left, "idle")
        coordinator.receiveCommit(initial.requestId!!, 8, left)
        coordinator.markLocalReady()
        val active = coordinator.receiveComputerReady(initial.requestId!!, 8).active
        val request = "15eca403-1c4d-4002-8b9b-23d6c3f9b1a8"
        assertNull(coordinator.receiveOffer(right, 99, request))
        val offer = coordinator.receiveOffer(right, 2, request)!!
        assertEquals(20_100L, offer.deadlineAt)
        assertEquals(active, offer.previous)
        assertEquals(ControlCoordinator.Phase.AWAITING, coordinator.receiveCommit(request, 9, right).phase)
        assertEquals(active, coordinator.snapshot().active)
        assertNull(coordinator.respondToOffer(offer.copy(generation = 3), true))
        now[0] = offer.deadlineAt
        assertNull(coordinator.respondToOffer(offer, true))
        assertEquals(ControlCoordinator.Phase.EXPIRED, coordinator.snapshot().phase)
        assertEquals(active, coordinator.snapshot().active)
        assertNull(coordinator.incomingOffer())
    }

    @Test fun incomingOfferRejectAndSourceReplacementRetainOldControl() {
        val coordinator = ControlCoordinator { 0L }
        val left = "010101010101"
        val right = "020202020202"
        coordinator.connect(left, "left", 1)
        coordinator.connect(right, "right", 2)
        val initial = coordinator.request(left, "idle")
        coordinator.receiveCommit(initial.requestId!!, 8, left)
        coordinator.markLocalReady()
        val active = coordinator.receiveComputerReady(initial.requestId!!, 8).active
        val offer = coordinator.receiveOffer(right, 2, "15eca403-1c4d-4002-8b9b-23d6c3f9b1a8")!!
        assertEquals("reject", coordinator.respondToOffer(offer, false))
        assertNull(coordinator.respondToOffer(offer, true))
        assertEquals(active, coordinator.snapshot().active)
        val next = coordinator.receiveOffer(right, 2, "15eca403-1c4d-4002-8b9b-23d6c3f9b1a9")!!
        coordinator.connect(right, "new-right", 3)
        assertNull(coordinator.respondToOffer(next, true))
        assertEquals(active, coordinator.snapshot().active)
    }

    @Test fun exactRevocationAndResultBindingsLeaveTheTransportAvailable() {
        val coordinator = ControlCoordinator { 0L }
        val computer = "010101010101"
        coordinator.connect(computer, "socket", 7)
        val first = coordinator.request(computer, "idle").requestId!!
        coordinator.receiveCommit(first, 4, computer)
        coordinator.markLocalReady()
        val owned = coordinator.receiveComputerReady(first, 4).active
        assertFalse(coordinator.revokeControl(computer, 8, 4))
        assertFalse(coordinator.revokeControl(computer, 7, 3))
        assertEquals(owned, coordinator.snapshot().active)
        assertTrue(coordinator.revokeControl(computer, 7, 4))
        assertFalse(coordinator.admit(computer, 7, 4))

        val next = coordinator.request(computer, "idle").requestId!!
        assertTrue(next != first)
        assertEquals(ControlCoordinator.Phase.PROCEEDING,
            coordinator.receiveResult(computer, 6, next, "failed", "state_changed").phase)
        assertEquals(ControlCoordinator.Phase.PROCEEDING,
            coordinator.receiveResult(computer, 7, first, "failed", "state_changed").phase)
        assertEquals(ControlCoordinator.Phase.FAILED,
            coordinator.receiveResult(computer, 7, next, "failed", "state_changed").phase)
    }

    @Test fun lateRevocationCanRetireOldGrantButCannotApproveSuccessor() {
        val coordinator = ControlCoordinator { 0L }
        val left = "010101010101"
        val right = "020202020202"
        val successor = "030303030303"
        coordinator.connect(left, "left", 1)
        coordinator.connect(right, "right", 2)
        coordinator.connect(successor, "successor", 3)
        val original = coordinator.request(left, "idle").requestId!!
        coordinator.receiveCommit(original, 7, left)
        coordinator.markLocalReady()
        val old = coordinator.receiveComputerReady(original, 7).active!!
        val deleted = coordinator.request(right, "idle").requestId!!
        coordinator.receiveCommit(deleted, 8, right)
        val overdue = ControlCoordinator.Revocation(deleted, old, right, 2, 8)
        coordinator.disconnect(right, 2)
        assertEquals(ControlCoordinator.RevokeAck.IGNORED, coordinator.noteRevokeAck(overdue, false))
        assertEquals(old, coordinator.snapshot().active)

        val next = coordinator.request(successor, "idle").requestId!!
        coordinator.receiveCommit(next, 9, successor)
        assertEquals(ControlCoordinator.RevokeAck.RETIRED, coordinator.noteRevokeAck(overdue, true))
        coordinator.receiveComputerReady(next, 9)
        assertFalse(coordinator.canSendLocalReady(next, 9, successor, 3))
        assertEquals(ControlCoordinator.Phase.COMMITTING, coordinator.snapshot().phase)
        assertEquals(next, coordinator.snapshot().requestId)
        assertNull(coordinator.snapshot().active)
        assertEquals(ControlCoordinator.RevokeAck.IGNORED, coordinator.noteRevokeAck(overdue, true))

        coordinator.receiveResult(successor, 3, next, "failed", "handoff_failed")
        val fresh = coordinator.request(successor, "idle").requestId!!
        coordinator.receiveCommit(fresh, 10, successor)
        assertTrue(coordinator.canSendLocalReady(fresh, 10, successor, 3))
        coordinator.markLocalReady()
        val newOwner = coordinator.receiveComputerReady(fresh, 10).active!!
        assertEquals(ControlCoordinator.RevokeAck.IGNORED, coordinator.noteRevokeAck(overdue, true))
        assertEquals(newOwner, coordinator.snapshot().active)
        assertTrue(coordinator.admit(successor, 3, 10))
    }

    @Test fun oldConnectionRevocationCannotRetireReplacementForSameComputer() {
        val coordinator = ControlCoordinator { 0L }
        val left = "010101010101"
        val right = "020202020202"
        coordinator.connect(left, "left", 1)
        coordinator.connect(right, "right", 2)
        val original = coordinator.request(left, "idle").requestId!!
        coordinator.receiveCommit(original, 7, left)
        coordinator.markLocalReady()
        val old = coordinator.receiveComputerReady(original, 7).active!!
        val deleted = coordinator.request(right, "idle").requestId!!
        coordinator.receiveCommit(deleted, 8, right)
        val overdue = ControlCoordinator.Revocation(deleted, old, right, 2, 8)
        coordinator.disconnect(right, 2)
        coordinator.connect(left, "replacement", 3)
        val current = coordinator.adoptConnection(left, 7, 3).active!!
        assertEquals(ControlCoordinator.RevokeAck.IGNORED, coordinator.noteRevokeAck(overdue, true))
        coordinator.disconnect(left, 1)
        assertEquals(current, coordinator.snapshot().active)
        assertTrue(coordinator.admit(left, 3, 7))
        assertFalse(coordinator.admit(left, 1, 7))
    }

    @Test fun migrationKeepsAliasesAndDoesNotGrantControl() {
        val legacy = mapOf(
            "name0" to "Work",
            "address0" to "aa:bb:cc:dd:ee:ff",
            "name1" to "Bad",
            "address1" to "not-a-mac",
            "name2" to "Home",
            "address2" to "AA:BB:CC:DD:EE:FF",
            "selected" to "2",
            "sendWithCtrl" to "true",
        )
        val migrated = ComputerStore.migrate(legacy, null)
        assertTrue(migrated.wrote)
        assertEquals(listOf("address1"), migrated.skipped)
        assertEquals(1, migrated.computers.size)
        assertEquals("Home", migrated.computers[0].alias)
        assertEquals(0, migrated.computers[0].order)
        assertTrue(migrated.computers[0].sendWithCtrl)
        assertTrue(migrated.backupJson.contains("address0"))
        val again = ComputerStore.migrate(legacy, migrated.computersJson)
        assertFalse(again.wrote)
        assertEquals("Home", again.computers[0].alias)
    }

    @Test fun oneActiveTargetSurvivesBusyRejectTimeoutAndCommitsOnlyAfterBothReady() {
        val now = longArrayOf(1_000L)
        val coordinator = ControlCoordinator { now[0] }
        coordinator.connect("AA:BB:CC:DD:EE:01", "c1", 1)
        coordinator.connect("AA:BB:CC:DD:EE:02", "c2", 2)
        coordinator.view("AA:BB:CC:DD:EE:02")
        val idle = coordinator.request("AA:BB:CC:DD:EE:01", "idle")
        assertEquals(ControlCoordinator.Phase.PROCEEDING, idle.phase)
        assertNull(idle.active)
        val commit = coordinator.receiveCommit(idle.requestId!!, 3, "AA:BB:CC:DD:EE:01")
        assertEquals(ControlCoordinator.Phase.COMMITTING, commit.phase)
        assertNull(coordinator.markLocalReady().active)
        val ready = coordinator.receiveComputerReady(idle.requestId!!, 3)
        assertEquals("AA:BB:CC:DD:EE:01", ready.active?.computerId)
        assertEquals(3, ready.active?.epoch)
        val page = ControlEntry.headline(coordinator.snapshot(), "zh")
        val notice = ControlEntry.headline(coordinator.snapshot(), "zh")
        assertEquals(page, notice)
        assertTrue(page.contains("AA:BB:CC:DD:EE:01"))

        val busy = coordinator.request("AA:BB:CC:DD:EE:02", "busy")
        assertEquals(ControlCoordinator.Phase.AWAITING, busy.phase)
        assertEquals("AA:BB:CC:DD:EE:01", busy.active?.computerId)
        assertEquals("AA:BB:CC:DD:EE:01", coordinator.decide("reject").active?.computerId)

        val waiting = coordinator.request("AA:BB:CC:DD:EE:02", "unknown")
        now[0] = waiting.deadlineAt!!
        val expired = coordinator.tick()
        assertEquals(ControlCoordinator.Phase.EXPIRED, expired.phase)
        assertEquals("AA:BB:CC:DD:EE:01", expired.active?.computerId)

        val again = coordinator.request("AA:BB:CC:DD:EE:02", "idle")
        coordinator.receiveCommit(again.requestId!!, 4, "AA:BB:CC:DD:EE:02")
        coordinator.markLocalReady()
        val held = coordinator.receiveComputerReady(again.requestId!!, 4)
        assertEquals("AA:BB:CC:DD:EE:01", held.active?.computerId)
        val revoke = ControlCoordinator.Revocation(again.requestId!!, held.active!!, "AA:BB:CC:DD:EE:02", 2, 4)
        assertEquals(ControlCoordinator.RevokeAck.PROCEED, coordinator.noteRevokeAck(revoke, true))
        assertEquals("AA:BB:CC:DD:EE:02", coordinator.snapshot().active?.computerId)
        assertFalse(coordinator.admit("AA:BB:CC:DD:EE:01", 1, 3))
        assertTrue(coordinator.admit("AA:BB:CC:DD:EE:02", 2, 4))
    }

    @Test fun finalWriteDropsAStaleGenerationAndKeepsMotionMerge() {
        val coordinator = ControlCoordinator { 0L }
        coordinator.connect("AA:BB:CC:DD:EE:01", "c1", 7)
        val requested = coordinator.request("AA:BB:CC:DD:EE:01", "idle")
        coordinator.receiveCommit(requested.requestId!!, 5, "AA:BB:CC:DD:EE:01")
        coordinator.markLocalReady()
        coordinator.receiveComputerReady(requested.requestId!!, 5)
        var admit = true
        val gate = GenerationGate(MotionQueue<String>(4)) { admit }
        val current = GenerationGate.WriteIdentity("AA:BB:CC:DD:EE:01", 7, 5)
        val later = GenerationGate.WriteIdentity("AA:BB:CC:DD:EE:01", 8, 9)
        assertTrue(gate.offerMotion(MotionQueue.MotionKind.MOVE, 1, 0, current))
        assertTrue(gate.offerMotion(MotionQueue.MotionKind.MOVE, 2, 0, current))
        val motion = gate.poll() as MotionQueue.Entry.Motion
        assertEquals(3, motion.dx)
        assertTrue(gate.commitHeld())
        assertTrue(gate.offer("up", current))
        val sent = gate.poll() as MotionQueue.Entry.Packet
        assertEquals("up", sent.value)
        assertTrue(gate.offer("queued", current))
        admit = false
        assertNull(gate.poll())
        assertFalse(gate.commitHeld())
        assertFalse(gate.offer("late", later))
        coordinator.disconnect("AA:BB:CC:DD:EE:01", 7)
        assertFalse(coordinator.admit("AA:BB:CC:DD:EE:01", 7, 5))
    }

    @Test fun storageSurvivesAddRenameRestartAndCorruptData() {
        val first = ComputerStore.migrate(emptyMap(), null)
        assertTrue(first.wrote)
        assertTrue(first.computers.isEmpty())
        val added = ComputerStore.add(first.computers, "aa:bb:cc:dd:ee:10", "Desk")
        val renamed = ComputerStore.rename(added, "AA:BB:CC:DD:EE:10", "Office")
        val moved = ComputerStore.changeAddress(renamed, "AA:BB:CC:DD:EE:10", "aa:bb:cc:dd:ee:11")
        val saved = ComputerStore.save(moved)
        val reread = ComputerStore.read(saved)
        assertEquals("Office", reread[0].alias)
        assertEquals("AA:BB:CC:DD:EE:11", reread[0].address)
        val restored = ComputerStore.restore(first.backupJson)
        assertTrue(restored.computers.isEmpty())
        try {
            ComputerStore.read("""{"schema":2,"computers":[{"address":"bad"}]}""")
            error("corrupt schema was accepted")
        } catch (exc: IllegalArgumentException) {
            assertEquals("schema", exc.message)
        }
        assertEquals("Office", ComputerStore.read(saved)[0].alias)
        val kept = ComputerStore.save(ComputerStore.add(emptyList(), "AA:BB:CC:DD:EE:10", "Home"))
        assertEquals(kept, ComputerStore.accept(kept, """{"schema":2}"""))
        assertEquals(kept, ComputerStore.accept(kept, """{"schema":2,"computers":"bad"}"""))
        assertTrue(ComputerStore.remove(ComputerStore.read(kept), "aa:bb:cc:dd:ee:10").isEmpty())
        assertEquals(kept, ComputerStore.accept(kept, """{"schema":20,"computers":[]}"""))
        assertEquals(kept, ComputerStore.accept(kept, """{"schema":2,"computers":[{"address":"AA:BB:CC:DD:EE:10" """))
        assertEquals(kept, ComputerStore.accept(kept, """{"schema":2,"computers":[{"address":"AA:BB:CC:DD:EE:10","alias":"Home","order":"0","sendWithCtrl":true}]}"""))
        val corrupt = ComputerStore.migrate(emptyMap(), """{"schema":2,"computers":[""")
        assertFalse(corrupt.wrote)
        assertEquals(listOf("corrupt"), corrupt.skipped)
        assertEquals("""{"schema":2,"computers":[""", corrupt.computersJson)
        val spaced = """{"schema":2, "computers":[{"address":"AA:BB:CC:DD:EE:10","alias":"A\u0042","order":0,"sendWithCtrl":false}]}"""
        assertEquals("AB", ComputerStore.read(spaced)[0].alias)
        assertEquals(kept, ComputerStore.accept(kept, """{"schema":02,"computers":[]}"""))
        assertEquals(kept, ComputerStore.accept(kept, """{"schema":2,"computers":[{"address":"AA:BB:CC:DD:EE:10","alias":"\q","order":0,"sendWithCtrl":false}]}"""))
        val alias = "A\nB\tC"
        val savedAlias = ComputerStore.save(ComputerStore.add(emptyList(), "AA:BB:CC:DD:EE:12", alias))
        assertEquals(alias, ComputerStore.read(savedAlias)[0].alias)
        assertEquals(alias, ComputerStore.read(ComputerStore.save(ComputerStore.read(savedAlias)))[0].alias)
        assertFalse(savedAlias.contains("\n"))
        assertFalse(savedAlias.contains("\t"))
        val rawControl = "{\"schema\":2,\"computers\":[{\"address\":\"AA:BB:CC:DD:EE:10\",\"alias\":\"bad\nline\",\"order\":0,\"sendWithCtrl\":false}]}"
        assertEquals(kept, ComputerStore.accept(kept, rawControl))
        assertEquals("""{"schema":2,"computers":[""", ComputerStore.migrate(emptyMap(), """{"schema":2,"computers":[""").computersJson)
    }

    @Test fun windowsReadyFrameArmsTheCoordinatorAndAStaleGenerationFails() {
        val session = V2ControlSession()
        val coordinator = ControlCoordinator { 0L }
        val ready = """{"v":2,"type":"ready","session":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","computerId":"010101010101","displayName":"Desk","controlEpoch":0,"active":false,"admission":"accepting","admissionVersion":1,"profile":{},"capabilities":{}}"""
        session.acceptReady(ready, V2HostFrame.decode(ready), coordinator, "01:01:01:01:01:01", "c1")
        val request = session.sendRequest(coordinator, "010101010101", "idle", 0, 1)
        assertTrue(request!!.contains("\"type\":\"control_request\""))
        val id = Regex("\"requestId\":\"([^\"]+)\"").find(request)!!.groupValues[1]
        session.applyHost(
            V2HostFrame.decode("""{"v":2,"type":"control_commit","session":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","seq":1,"requestId":"$id","controlEpoch":2,"computerId":"010101010101","phoneId":"001122334455"}"""),
            coordinator,
        )
        assertNull(coordinator.snapshot().active)
        session.applyHost(V2HostFrame.decode("""{"v":2,"type":"control_ready","session":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","seq":2,"requestId":"$id","controlEpoch":2}"""), coordinator)
        coordinator.markLocalReady()
        assertEquals("010101010101", coordinator.snapshot().active?.computerId)
        coordinator.connect("AA:BB:CC:DD:EE:99", "n1", 4)
        val waiting = coordinator.request("AA:BB:CC:DD:EE:99", "unknown")
        assertEquals(ControlCoordinator.Phase.AWAITING, waiting.phase)
        coordinator.connect("AA:BB:CC:DD:EE:99", "n2", 5)
        assertEquals(ControlCoordinator.Phase.FAILED, coordinator.snapshot().phase)
        assertEquals("010101010101", coordinator.snapshot().active?.computerId)
        assertEquals("010101010101", session.computerId)
        session.noteSnapshot(V2HostFrame.decode("""{"v":2,"type":"snapshot","session":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","seq":3,"admission":"accepting","receiverState":"busy","controlEpoch":4,"admissionVersion":9,"active":false}"""))
        val observed = session.requestFromSnapshot(coordinator)
        assertTrue(observed!!.contains("\"receiverState\":\"busy\""))
        assertTrue(observed.contains("\"controlEpoch\":4"))
        assertTrue(observed.contains("\"admissionVersion\":9"))
        assertFalse(observed.contains("unknown"))
    }

    @Test fun switchDoesNotActivateUntilTheOldRevokeIsAcked() {
        val coordinator = ControlCoordinator { 0L }
        coordinator.connect("010101010101", "left", 1)
        val first = coordinator.request("010101010101", "idle")
        coordinator.receiveCommit(first.requestId!!, 1, "010101010101")
        coordinator.receiveComputerReady(first.requestId!!, 1)
        coordinator.markLocalReady()
        coordinator.connect("020202020202", "right", 1)
        val second = coordinator.request("020202020202", "idle")
        coordinator.receiveCommit(second.requestId!!, 2, "020202020202")
        coordinator.receiveComputerReady(second.requestId!!, 2)
        coordinator.markLocalReady()
        assertEquals("010101010101", coordinator.snapshot().active?.computerId)
        val revoke = ControlCoordinator.Revocation(
            second.requestId!!, coordinator.snapshot().active!!, "020202020202", 1, 2,
        )
        assertEquals(ControlCoordinator.RevokeAck.PROCEED, coordinator.noteRevokeAck(revoke, true))
        assertEquals("020202020202", coordinator.snapshot().active?.computerId)
    }

    @Test fun oldMotionKeepsItsIdentityWhenALaterMotionUsesAnotherGeneration() {
        var live = setOf(
            GenerationGate.WriteIdentity("010101010101", 1, 1),
            GenerationGate.WriteIdentity("010101010101", 2, 2),
        )
        val gate = GenerationGate(MotionQueue<String>(8)) { it in live }
        val old = GenerationGate.WriteIdentity("010101010101", 1, 1)
        val newer = GenerationGate.WriteIdentity("010101010101", 2, 2)
        assertTrue(gate.offerMotion(MotionQueue.MotionKind.MOVE, 3, 0, old))
        assertTrue(gate.offer("tap", old))
        assertTrue(gate.offerMotion(MotionQueue.MotionKind.MOVE, 5, 0, newer))
        live = setOf(newer)
        assertNull(gate.poll())
        assertNull(gate.poll())
        val current = gate.poll() as MotionQueue.Entry.Motion
        assertEquals(5, current.dx)
        assertEquals(newer, current.controlIdentity)
        live = emptySet()
        assertFalse(gate.commitHeld())
    }

    @Test fun saveSlotRoundTripsThroughTheSchemaTheActivityWrites() {
        val stored = ComputerStore.save(ComputerStore.upsertSlot(emptyList(), 1, "Desk", "AA:BB:CC:DD:EE:22"))
        val loaded = ComputerStore.read(stored)
        assertEquals("Desk", loaded.single().alias)
        assertEquals(1, loaded.single().order)
    }

    @Test fun helloMatchesTheWindowsFieldNames() {
        val hello = ControlProtocol.hello()
        assertTrue(ControlProtocol.isControlHello(hello))
        assertFalse(hello.contains("deviceId"))
        assertEquals("f3a1c0de-7b64-4e2a-9d10-6c8b5a4e2107", ControlProtocol.SERVICE_UUID)
        assertEquals("34887e25-a743-4d02-84c3-19f19d8cca32", ControlProtocol.V1_SERVICE_UUID)
    }
}
