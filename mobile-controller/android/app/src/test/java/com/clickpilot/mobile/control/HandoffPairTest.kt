package com.clickpilot.mobile.control

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.Intent
import android.net.Uri
import android.os.Looper
import com.clickpilot.mobile.BluetoothClient
import com.clickpilot.mobile.ProfileRoute
import com.clickpilot.mobile.RemoteSessionService
import com.clickpilot.mobile.SavedTarget
import org.json.JSONObject
import org.robolectric.Robolectric
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import java.util.concurrent.TimeUnit
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.ByteArrayInputStream
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.net.ServerSocket
import java.net.Socket
import java.nio.ByteBuffer
import java.util.Collections
import java.util.concurrent.CountDownLatch

/**
 * Production phone loop against two independent Windows services.
 * The test does not call markLocalReady, noteRevokeAck, or settle_voice.
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [28])
class HandoffPairTest {
    @Test
    fun invitationRequiresAFreshConnectionAndRevocationEndsControl() {
        val root = checkoutRoot()
        val head = gitHead(root)
        val script = File(root, "apps/windows/rc003/tests/handoff_pair_server.py")
        val process = ProcessBuilder(pythonCommand(root) + listOf(script.absolutePath, "--admission"))
            .redirectErrorStream(true).apply {
                environment()["PYTHONPATH"] = File(root, "apps/windows/rc003/src").absolutePath
                environment()["PYTHONUTF8"] = "1"
            }.start()
        val lines = Collections.synchronizedList(mutableListOf<String>())
        val output = Thread({ process.inputStream.bufferedReader().forEachLine { lines += it } }, "admission-output")
        output.start()
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val saved = SavedTarget("Test computer", "01:01:01:01:01:01")
        val failures = mutableListOf<String>()
        fun await(label: String, condition: () -> Boolean) {
            waitFor(lines, head, label) {
                shadowOf(Looper.getMainLooper()).idle()
                if (condition()) "ok" else null
            }
        }
        fun write(command: String) {
            process.outputStream.write("$command\n".toByteArray(Charsets.UTF_8))
            process.outputStream.flush()
        }
        fun host(command: String) {
            write(command)
            await(command) { "DONE $command" in lines }
        }
        try {
            val ready = waitFor(lines, head) { seen(lines).firstOrNull { it.startsWith("READY ") } }
            val port = ready.removePrefix("READY ").toInt()
            service.attach(object : BluetoothClient.Listener {
                override fun onStatus(status: String) = Unit
                override fun onMessage(message: JSONObject) {
                    if (message.optString("type") == "control_connect_failed") failures += message.optString("code")
                }
            })
            fun request() {
                check(service.requestControl(saved) {
                    service.client.connectControlTransport(saved.address, service.coordinator) {
                        DeletionTransport(Socket("127.0.0.1", port))
                    }
                })
            }
            fun inactive() = service.coordinator.snapshot().active == null && !service.client.controlReady(saved.address)
            fun expectDenial() {
                val count = failures.size
                request()
                await("denial") { failures.size > count && !service.hasControlForeground() }
                check(failures.drop(count) == listOf("unauthorized"))
                check(inactive())
            }
            fun connect() {
                request()
                await("active control") { service.coordinator.snapshot().active?.computerId == "010101010101" }
            }
            expectDenial()
            host("EMPTY")
            host("INVITE")
            expectDenial()
            host("APPROVE")
            check(inactive())
            connect()
            service.client.setInputEnabled(true)
            check(service.client.sendAction("keyboard.enter"))
            await("single action") { "INPUT LEFT keyboard.enter" in lines }
            host("PAUSE")
            await("paused") { inactive() }
            check(!service.client.sendAction("keyboard.enter"))
            host("RESUME")
            check(inactive())
            connect()
            host("REVOKE")
            await("revoked") { inactive() }
            check(!service.client.sendAction("keyboard.enter"))
            expectDenial()
            check(seen(lines).filter { it.startsWith("INPUT ") } == listOf("INPUT LEFT keyboard.enter"))
        } finally {
            controller.destroy()
            runCatching { write("STOP") }
            if (!process.waitFor(5, TimeUnit.SECONDS)) process.destroyForcibly()
            output.join(5_000)
        }
        check(process.exitValue() == 0) { seen(lines) }
    }

    @Test
    fun deletingCommittingTargetRetiresOldOwnerAfterActualWindowsRevokeAck() {
        deletionPair { pair ->
            pair.recordMessages()
            val old = requireNotNull(pair.service.coordinator.snapshot().active)
            val ack = pair.left.hold("control_revoke_ack")
            check(pair.service.requestControl(pair.rightSaved, device = null))
            val revoked = JSONObject(ack.await())
            val committing = pair.service.coordinator.snapshot()
            check(committing.phase == ControlCoordinator.Phase.COMMITTING)
            check(revoked.getBoolean("invalidated"))
            check(revoked.getString("requestId") == committing.requestId)
            check(revoked.getInt("controlEpoch") == old.epoch)
            check(revoked.getString("computerId") == old.computerId)

            val retiredTarget = pair.right
            pair.removeRight()
            check(pair.service.coordinator.snapshot().phase == ControlCoordinator.Phase.FAILED)
            check(pair.service.coordinator.snapshot().active == old)
            check(pair.service.client.sendAction("keyboard.tab"))
            pair.await { pair.left.wrote("action", "keyboard.tab") }
            ack.release.countDown()
            pair.await { pair.service.client.controlReceiverState(pair.leftSaved.address) == "idle" }
            pair.await { pair.messages.any { it.optString("code") == "stale_control" } }
            check(pair.service.coordinator.snapshot().active == null) { pair.service.coordinator.snapshot() }
            check(pair.service.coordinator.snapshot().phase == ControlCoordinator.Phase.FAILED)
            check(!pair.service.coordinator.admit(old.computerId, old.generation, old.epoch))
            check(!pair.service.client.sendAction("keyboard.enter"))
            check(pair.logs.none { it == "INPUT LEFT keyboard.tab" || it.startsWith("INPUT RIGHT") })
            check(!retiredTarget.wrote("control_ready"))

            // The retired host's pending transaction still owns its deadline.
            pair.step(3.0)
            pair.readdRight()
            check(pair.service.coordinator.snapshot().active == null)
            pair.await { pair.service.client.controlReceiverState(pair.rightSaved.address) == "idle" }
            check(pair.service.requestControl(pair.rightSaved, device = null))
            pair.await { pair.service.coordinator.snapshot().active?.computerId == "020202020202" }
            check(pair.service.client.sendAction("keyboard.enter"))
            pair.await { "INPUT RIGHT keyboard.enter" in pair.logs }
            check(!retiredTarget.wrote("control_ready"))
        }
    }

    @Test
    fun deletingAwaitingTargetKeepsUnrevokedOwnerAndClearsOffer() {
        deletionPair { pair ->
            val old = requireNotNull(pair.service.coordinator.snapshot().active)
            val request = "df1df3a7-39b9-4a6c-b97b-3602c0b94841"
            pair.command("OFFER RIGHT $request")
            pair.await { pair.service.incomingControlOffer?.requestId == request }
            check(pair.service.coordinator.snapshot().phase == ControlCoordinator.Phase.AWAITING)
            check(pair.notifications.activeNotifications.any { it.notification.channelId == "incoming_control" })
            pair.removeRight()
            check(pair.service.coordinator.snapshot().active == old)
            pair.await { pair.service.incomingControlOffer == null }
            check(pair.notifications.activeNotifications.none { it.notification.channelId == "incoming_control" })
            check(pair.service.client.sendAction("keyboard.escape"))
            pair.await { "INPUT LEFT keyboard.escape" in pair.logs }
        }
    }

    @Test
    fun deletingProceedingTargetKeepsUnrevokedOwnerAndRetiresHeldCommit() {
        deletionPair { pair ->
            val old = requireNotNull(pair.service.coordinator.snapshot().active)
            val proceeding = pair.right
            val commit = proceeding.hold("control_commit")
            pair.await { pair.service.client.controlReceiverState(pair.rightSaved.address) == "idle" }
            check(pair.service.requestControl(pair.rightSaved, device = null))
            commit.await()
            check(pair.service.coordinator.snapshot().phase == ControlCoordinator.Phase.PROCEEDING)
            pair.removeRight()
            commit.release.countDown()
            check(pair.service.coordinator.snapshot().phase == ControlCoordinator.Phase.FAILED)
            check(pair.service.coordinator.snapshot().active == old)
            check(!proceeding.wrote("control_ready"))
            check(pair.service.client.sendAction("keyboard.escape"))
            pair.await { "INPUT LEFT keyboard.escape" in pair.logs }
        }
    }

    @Test
    fun negativeRevocationAckCannotRemoveOldPhoneGrant() {
        deletionPair { pair ->
            val old = requireNotNull(pair.service.coordinator.snapshot().active)
            val ack = pair.left.hold("control_revoke_ack") { it.put("invalidated", false) }
            check(pair.service.requestControl(pair.rightSaved, device = null))
            check(JSONObject(ack.await()).getBoolean("invalidated"))
            ack.release.countDown()
            pair.await { pair.service.coordinator.snapshot().phase == ControlCoordinator.Phase.FAILED }
            check(pair.service.coordinator.snapshot().active == old)
            check(!pair.right.wrote("control_ready"))
        }
    }

    @Test
    fun mismatchedLateRevocationAckCannotRemoveOldPhoneGrant() {
        val mismatches = mapOf(
            "requestId" to "df1df3a7-39b9-4a6c-b97b-3602c0b94841",
            "connectionId" to "wrong-socket",
            "controlEpoch" to 99,
            "computerId" to "030303030303",
        )
        for ((field, value) in mismatches) {
            deletionPair { pair ->
                val old = requireNotNull(pair.service.coordinator.snapshot().active)
                val ack = pair.left.hold("control_revoke_ack") { it.put(field, value) }
                check(pair.service.requestControl(pair.rightSaved, device = null))
                check(JSONObject(ack.await()).getBoolean("invalidated"))
                pair.removeRight()
                ack.release.countDown()
                // The following genuine snapshot proves the reader consumed the altered ACK.
                pair.await { pair.service.client.controlReceiverState(pair.leftSaved.address) == "idle" }
                check(pair.service.coordinator.snapshot().active == old) { "mismatched $field retired the grant" }
                check(!pair.right.wrote("control_ready"))
            }
        }
    }

    private fun deletionPair(scenario: (DeletionPair) -> Unit) {
        val root = checkoutRoot()
        val head = gitHead(root)
        val script = File(root, "apps/windows/rc003/tests/handoff_pair_server.py")
        val process = ProcessBuilder(pythonCommand(root) + script.absolutePath).redirectErrorStream(true).apply {
            environment()["PYTHONPATH"] = File(root, "apps/windows/rc003/src").absolutePath
            environment()["PYTHONUTF8"] = "1"
        }.start()
        val lines = Collections.synchronizedList(mutableListOf<String>())
        val output = Thread({ process.inputStream.bufferedReader().forEachLine { lines.add(it) } }, "delete-pair-output")
        output.start()
        val app: Application = RuntimeEnvironment.getApplication()
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val transports = mutableListOf<DeletionTransport>()
        fun command(value: String) {
            process.outputStream.write("$value\n".toByteArray(Charsets.UTF_8))
            process.outputStream.flush()
        }
        try {
            val ready = waitFor(lines, head) { seen(lines).firstOrNull { it.startsWith("READY ") } }
            val ports = ready.removePrefix("READY ").split(" ")
            val pair = DeletionPair(
                controller.get(), requireNotNull(app.getSystemService(NotificationManager::class.java)),
                ports, lines, transports,
                { check -> waitFor(lines, head) {
                    shadowOf(Looper.getMainLooper()).idle()
                    if (check()) "observed" else null
                } },
                ::command,
            )
            pair.start()
            scenario(pair)
        } finally {
            controller.destroy()
            transports.forEach(DeletionTransport::close)
            runCatching { command("STOP") }
            if (!process.waitFor(5, TimeUnit.SECONDS)) process.destroyForcibly()
            output.join(5_000)
        }
    }

    private inner class DeletionPair(
        val service: RemoteSessionService,
        val notifications: NotificationManager,
        private val ports: List<String>,
        val logs: List<String>,
        private val transports: MutableList<DeletionTransport>,
        val await: (() -> Boolean) -> Unit,
        val command: (String) -> Unit,
    ) {
        val leftSaved = SavedTarget("Left computer", "01:01:01:01:01:01")
        val rightSaved = SavedTarget("Right computer", "02:02:02:02:02:02")
        lateinit var left: DeletionTransport
        lateinit var right: DeletionTransport
        val messages = mutableListOf<JSONObject>()
        private var records = ComputerStore.add(emptyList(), leftSaved.address, leftSaved.name)

        private fun connect(index: Int, saved: SavedTarget): DeletionTransport {
            val transport = DeletionTransport(Socket("127.0.0.1", ports[index].toInt()))
            transports += transport
            service.client.connectControlTransport(saved.address, service.coordinator) { transport }
            return transport
        }

        fun start() {
            readdRight()
            check(service.requestControl(leftSaved) { left = connect(0, leftSaved) })
            await {
                service.coordinator.snapshot().active?.computerId == "010101010101" &&
                    service.client.controlReceiverState(leftSaved.address) == "self" &&
                    service.client.controlReceiverState(rightSaved.address) == "idle"
            }
            service.client.setInputEnabled(true)
        }

        fun removeRight() {
            service.client.removeControlComputer(rightSaved.address)
            records = ComputerStore.remove(records, rightSaved.address)
            service.installControlComputers(records, leftSaved.address)
            check(records.none { it.address == rightSaved.address })
            check(!service.client.controlReady(rightSaved.address))
            check(service.profileRoute(rightSaved.address) == null)
        }

        fun recordMessages() {
            service.attach(object : BluetoothClient.Listener {
                override fun onStatus(status: String) = Unit
                override fun onMessage(message: JSONObject) { messages += message }
            })
        }

        fun readdRight() {
            records = ComputerStore.add(records, rightSaved.address, rightSaved.name)
            service.installControlComputers(records, leftSaved.address)
            right = connect(1, rightSaved)
        }

        fun step(seconds: Double) {
            val previous = seen(logs).count { it.startsWith("STEPPED") }
            command("STEP $seconds")
            await { seen(logs).count { it.startsWith("STEPPED") } > previous }
        }
    }

    private class HeldFrame(val type: String, private val rewrite: ((JSONObject) -> JSONObject)?) {
        private val received = CountDownLatch(1)
        val release = CountDownLatch(1)
        private lateinit var payload: String

        fun pause(frame: String): String {
            payload = frame
            received.countDown()
            check(release.await(12, TimeUnit.SECONDS)) { "unreleased $type" }
            return rewrite?.invoke(JSONObject(frame))?.toString() ?: frame
        }

        fun await(): String {
            check(received.await(12, TimeUnit.SECONDS)) { "did not receive $type" }
            return payload
        }
    }

    private inner class DeletionTransport(private val socket: Socket) : BluetoothClient.ControlSocket {
        @Volatile private var held: HeldFrame? = null
        @Volatile var pongs: Int = 0
            private set
        private val writes = Collections.synchronizedList(mutableListOf<JSONObject>())
        private val wireInput = socket.getInputStream()
        private val wireOutput = socket.getOutputStream()
        override fun connect() = Unit
        override fun close() {
            held?.release?.countDown()
            socket.close()
        }

        fun hold(type: String, rewrite: ((JSONObject) -> JSONObject)? = null): HeldFrame =
            HeldFrame(type, rewrite).also { held = it }
        fun wrote(type: String, action: String? = null): Boolean = synchronized(writes) {
            writes.any { it.optString("type") == type && (action == null || it.optString("id") == action) }
        }

        override val input = object : InputStream() {
            private var buffered = ByteArrayInputStream(byteArrayOf())
            override fun read(): Int {
                val byte = ByteArray(1)
                return if (read(byte, 0, 1) < 0) -1 else byte[0].toInt() and 0xff
            }
            override fun read(target: ByteArray, offset: Int, length: Int): Int {
                if (length == 0) return 0
                if (buffered.available() == 0) {
                    val raw = readFrame(wireInput)
                    val type = JSONObject(raw).optString("type")
                    if (type == "pong") pongs += 1
                    val intercepted = held?.takeIf { type == it.type }
                    val frame = intercepted?.pause(raw) ?: raw
                    val body = frame.toByteArray(Charsets.UTF_8)
                    buffered = ByteArrayInputStream(ByteBuffer.allocate(4 + body.size).putInt(body.size).put(body).array())
                }
                return buffered.read(target, offset, length)
            }
        }
        override val output = object : OutputStream() {
            override fun write(b: Int) = wireOutput.write(b)
            override fun write(b: ByteArray, offset: Int, length: Int) {
                wireOutput.write(b, offset, length)
                writes += JSONObject(String(b, offset + 4, length - 4, Charsets.UTF_8))
            }
        }
    }

    @Test
    @Config(sdk = [34])
    fun windowsOffersUsePhoneForegroundAndTokenedBackgroundDecisions() {
        val root = checkoutRoot()
        val head = gitHead(root)
        val python = pythonCommand(root)
        val script = File(root, "apps/windows/rc003/tests/handoff_pair_server.py")
        val source = File(root, "apps/windows/rc003/src")
        val process = ProcessBuilder(python + script.absolutePath).redirectErrorStream(true).apply {
            environment()["PYTHONPATH"] = source.absolutePath
            environment()["PYTHONUTF8"] = "1"
        }.start()
        val lines = Collections.synchronizedList(mutableListOf<String>())
        Thread({ process.inputStream.bufferedReader().forEachLine { lines.add(it) } }, "offer-pair-output").start()
        val app: Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val notifications = requireNotNull(app.getSystemService(NotificationManager::class.java))
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val left = "010101010101"
        val right = "020202020202"
        val foreground = object : BluetoothClient.Listener {
            override fun onStatus(status: String) = Unit
            override fun onMessage(message: JSONObject) = Unit
        }
        val sockets = mutableListOf<Socket>()
        fun command(text: String) {
            process.outputStream.write((text + "\n").toByteArray())
            process.outputStream.flush()
        }
        fun waitForPhone(check: () -> Boolean) {
            waitFor(lines, head) {
                shadowOf(Looper.getMainLooper()).idle()
                if (check()) "phone" else null
            }
        }
        fun open(port: String, saved: SavedTarget) {
            service.client.connectControlTransport(saved.address, service.coordinator) {
                val socket = Socket("127.0.0.1", port.toInt())
                sockets += socket
                object : BluetoothClient.ControlSocket {
                    override fun connect() = Unit
                    override val input get() = socket.getInputStream()
                    override val output get() = socket.getOutputStream()
                    override fun close() = socket.close()
                }
            }
        }
        fun active() = service.coordinator.snapshot().active?.computerId
        fun incomingAction(index: Int): Intent {
            val notice = notifications.activeNotifications.single { it.notification.channelId == "incoming_control" }
            return shadowOf(notice.notification.actions[index].actionIntent).savedIntent
        }
        try {
            val ready = waitFor(lines, head) { seen(lines).firstOrNull { it.startsWith("READY ") } }
            val ports = ready.removePrefix("READY ").split(" ")
            val leftSaved = SavedTarget("Left computer", "01:01:01:01:01:01")
            val rightSaved = SavedTarget("Right computer", "02:02:02:02:02:02")
            val records = ComputerStore.add(ComputerStore.add(emptyList(), leftSaved.address, leftSaved.name),
                rightSaved.address, rightSaved.name)
            service.installControlComputers(records, leftSaved.address)
            check(service.requestControl(leftSaved) { open(ports[0], leftSaved) })
            check(service.client.cancelOpeningControlSwitch())
            open(ports[1], rightSaved)
            waitForPhone {
                service.client.controlReceiverState(leftSaved.address) != null &&
                    service.client.controlReceiverState(rightSaved.address) != null
            }
            val first = "df1df3a7-39b9-4a6c-b97b-3602c0b94801"
            command("OFFER LEFT $first")
            waitFor(lines, head) { seen(lines).firstOrNull { it == "PHONE_DECISION $left $first accept" } }
            waitForPhone { active() == left }
            check(service.incomingControlOffer == null)

            service.attach(foreground)
            service.client.setInputEnabled(true)
            val busy = "df1df3a7-39b9-4a6c-b97b-3602c0b94802"
            command("OFFER RIGHT $busy")
            waitForPhone { service.incomingControlOffer?.requestId == busy }
            check(active() == left)
            check(notifications.activeNotifications.none { it.notification.channelId == "incoming_control" })
            check(service.client.sendAction("keyboard.escape"))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT LEFT keyboard.escape" } }
            service.detach(foreground)

            val previousPresentation = incomingAction(0)
            service.attach(foreground)
            service.onStartCommand(previousPresentation, 0, 1)
            check(service.incomingControlOffer?.requestId == busy)
            service.detach(foreground)
            val oldReject = incomingAction(0)
            check(previousPresentation.data != oldReject.data)
            val stale = Intent(oldReject).setData(Uri.parse("buttonpoint://control-offer/expired"))
            service.onStartCommand(stale, 0, 2)
            check(service.incomingControlOffer?.requestId == busy)
            service.onStartCommand(oldReject, 0, 3)
            waitFor(lines, head) { seen(lines).firstOrNull { it == "PHONE_DECISION $right $busy reject" } }
            check(active() == left)
            check(service.incomingControlOffer == null)

            val next = "df1df3a7-39b9-4a6c-b97b-3602c0b94803"
            command("OFFER RIGHT $next")
            waitForPhone { service.incomingControlOffer?.requestId == next }
            service.onStartCommand(oldReject, 0, 4)
            check(service.incomingControlOffer?.requestId == next)
            check(active() == left)
            service.onStartCommand(incomingAction(1), 0, 5)
            waitFor(lines, head) { seen(lines).firstOrNull { it == "PHONE_DECISION $right $next accept" } }
            waitForPhone { active() == right }
            service.client.setInputEnabled(true)
            check(service.client.sendAction("keyboard.enter"))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT RIGHT keyboard.enter" } }
            check(seen(lines).none { it == "INPUT LEFT keyboard.enter" })
            check(service.incomingControlOffer == null)

            val standbyGeneration = service.coordinator.snapshot().active!!.generation
            command("END_CONTROL RIGHT")
            waitFor(lines, head) { seen(lines).firstOrNull { it == "END_CONTROL RIGHT True" } }
            waitForPhone { active() == null && service.client.controlReceiverState(rightSaved.address) == "idle" }
            check(service.client.controlProfileGeneration(right) == standbyGeneration)
            check(!service.client.sendAction("keyboard.tab"))

            check(service.requestControl(rightSaved, device = null))
            waitForPhone { active() == right }
            check(service.coordinator.snapshot().active!!.generation == standbyGeneration)
            check(service.client.sendAction("keyboard.tab"))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT RIGHT keyboard.tab" } }

            command("END_CONTROL RIGHT")
            waitForPhone { active() == null && service.client.controlReceiverState(rightSaved.address) == "idle" }
            val reopen = "df1df3a7-39b9-4a6c-b97b-3602c0b94804"
            command("OFFER RIGHT $reopen")
            waitFor(lines, head) { seen(lines).firstOrNull { it == "PHONE_DECISION $right $reopen accept" } }
            waitForPhone { active() == right }
            check(service.coordinator.snapshot().active!!.generation == standbyGeneration)
        } finally {
            controller.destroy()
            sockets.forEach { it.close() }
            runCatching { command("STOP") }
            if (!process.waitFor(5, TimeUnit.SECONDS)) process.destroyForcibly()
        }
    }

    @Test
    @Config(sdk = [34])
    fun mappingsOnStandbyComputerKeepTheActiveProfileAndRouteLiteralGuard() {
        val root = checkoutRoot()
        val head = gitHead(root)
        val python = pythonCommand(root)
        val script = File(root, "apps/windows/rc003/tests/handoff_pair_server.py")
        val source = File(root, "apps/windows/rc003/src")
        val process = ProcessBuilder(python + script.absolutePath).redirectErrorStream(true).apply {
            environment()["PYTHONPATH"] = source.absolutePath
            environment()["PYTHONUTF8"] = "1"
        }.start()
        val lines = Collections.synchronizedList(mutableListOf<String>())
        val messages = mutableListOf<JSONObject>()
        Thread({ process.inputStream.bufferedReader().forEachLine { lines.add(it) } }, "profile-pair-output").start()
        val app: Application = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS)
        val controller = Robolectric.buildService(RemoteSessionService::class.java).create()
        val service = controller.get()
        val left = "010101010101"
        val right = "020202020202"
        val sockets = mutableListOf<Socket>()
        fun command(text: String) {
            process.outputStream.write((text + "\n").toByteArray())
            process.outputStream.flush()
        }
        fun waitForPhone(check: () -> Boolean) {
            waitFor(lines, head) {
                shadowOf(Looper.getMainLooper()).idle()
                if (check()) "phone" else null
            }
        }
        fun open(port: String, saved: SavedTarget) {
            service.client.connectControlTransport(saved.address, service.coordinator) {
                val socket = Socket("127.0.0.1", port.toInt())
                sockets += socket
                object : BluetoothClient.ControlSocket {
                    override fun connect() = Unit
                    override val input get() = socket.getInputStream()
                    override val output get() = socket.getOutputStream()
                    override fun close() = socket.close()
                }
            }
        }
        fun active() = service.coordinator.snapshot().active
        try {
            val ready = waitFor(lines, head) { seen(lines).firstOrNull { it.startsWith("READY ") } }
            val ports = ready.removePrefix("READY ").split(" ")
            val leftSaved = SavedTarget("Left computer", "01:01:01:01:01:01")
            val rightSaved = SavedTarget("Right computer", "02:02:02:02:02:02")
            service.installControlComputers(ComputerStore.add(
                ComputerStore.add(emptyList(), leftSaved.address, leftSaved.name), rightSaved.address, rightSaved.name,
            ), rightSaved.address)
            service.attach(object : BluetoothClient.Listener {
                override fun onStatus(status: String) = Unit
                override fun onMessage(message: JSONObject) { messages += message }
            })
            check(service.requestControl(leftSaved) { open(ports[0], leftSaved) })
            open(ports[1], rightSaved)
            waitForPhone { active()?.computerId == left && service.profileRoute(right) != null }
            val route = requireNotNull(service.profileRoute(rightSaved.address))
            check(route is ProfileRoute.Control && route.address == right)
            check(service.requestProfile(route))
            waitForPhone { service.profileForRoute(route).revision == 0 }
            check(service.saveProfile(route, 0, JSONObject().put("keyboard.enter", "keyboard.escape")))
            waitForPhone { service.profileForRoute(route).revision == 1 }
            check(service.profileForRoute(route).bindings["keyboard.enter"] == "keyboard.escape")
            check(service.profileFor(active()).revision == 0 && service.profileFor(active()).bindings.isEmpty())
            check(active()?.computerId == left)
            service.client.setInputEnabled(true)
            check(service.client.sendAction("keyboard.enter", requireLiteral = true))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT LEFT keyboard.enter" } }

            command("PROFILE RIGHT 1 keyboard.backspace")
            waitFor(lines, head) { seen(lines).firstOrNull { it == "PROFILE RIGHT 2" } }
            check(service.saveProfile(route, 1, JSONObject().put("keyboard.enter", "keyboard.tab")))
            waitForPhone { service.profileForRoute(route).revision == 2 }
            check(service.profileForRoute(route).bindings["keyboard.enter"] == "keyboard.backspace")
            check(messages.any { it.optString("code") == "profile_conflict" && it.optString("computerId") == right })

            service.client.removeControlComputer(rightSaved.address)
            open(ports[1], rightSaved)
            waitForPhone { service.profileRoute(right)?.let { it != route } == true }
            check(!service.requestProfile(route))
            check(!service.saveProfile(route, 2, JSONObject().put("keyboard.enter", "keyboard.escape")))
            check(service.requestControl(rightSaved, device = null))
            waitForPhone { active()?.computerId == right && service.profileFor(active()).revision == 2 }
            check(service.client.sendAction("keyboard.enter"))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT RIGHT keyboard.backspace" } }
            check(service.client.sendAction("keyboard.enter", requireLiteral = true))
            waitForPhone { messages.any { it.optString("code") == "action_mapping_changed" && it.optString("computerId") == right } }
            check(seen(lines).count { it == "INPUT RIGHT keyboard.backspace" } == 1)
            check(seen(lines).none { it == "INPUT RIGHT keyboard.enter" })
        } finally {
            controller.destroy()
            sockets.forEach { it.close() }
            runCatching { command("STOP") }
            if (!process.waitFor(5, TimeUnit.SECONDS)) process.destroyForcibly()
        }
    }

    @Test fun phoneInputWaitsForRealCleanupThenSwitches() {
        val root = checkoutRoot()
        val head = gitHead(root)
        val python = pythonCommand(root)
        val script = File(root, "apps/windows/rc003/tests/handoff_pair_server.py")
        val source = File(root, "apps/windows/rc003/src")
        val process = ProcessBuilder(python + script.absolutePath)
            .redirectErrorStream(true)
            .apply {
                environment()["PYTHONPATH"] = source.absolutePath
                environment()["PYTHONUTF8"] = "1"
            }
            .start()
        val lines = Collections.synchronizedList(mutableListOf<String>())
        Thread({ process.inputStream.bufferedReader().forEachLine { lines.add(it) } }, "pair-output").start()
        val sockets = mutableListOf<Socket>()
        try {
            val ready = waitFor(lines, head) { seen(lines).firstOrNull { it.startsWith("READY ") } }
            val ports = ready.removePrefix("READY ").split(" ")
            val coordinator = ControlCoordinator { System.currentTimeMillis() }
            val phone = V2Phone(coordinator)
            val client = BluetoothClient(object : BluetoothClient.Listener {
                override fun onStatus(status: String) = Unit
                override fun onMessage(message: org.json.JSONObject) = Unit
            })
            client.attachControl(phone)
            client.setInputEnabled(true)
            val left = connect(phone, sockets, ports[0], "010101010101")
            val right = connect(phone, sockets, ports[1], "020202020202")
            check(left.awaitReady(8_000)) { dump(lines, root, head, python) }
            check(right.awaitReady(8_000)) { dump(lines, root, head, python) }
            waitFor(lines, head) {
                if (left.session.observedAdmission != 0 && right.session.observedAdmission != 0) "seen" else null
            }
            check(left.requestFromSnapshot() != null)
            waitFor(lines, head) {
                if (coordinator.snapshot().active?.computerId == "010101010101") "owned" else null
            }
            waitFor(lines, head) { left.connectionId.takeIf { it.isNotEmpty() } }
            val token = client.beginTouchpadGesture()
            check(token != null)
            check(client.move(1, 0, token))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT LEFT move" } }
            check(client.voiceStart("rec-1", "general"))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "SESSION prepare" } }
            waitFor(lines, head) { seen(lines).firstOrNull { it == "VOICE" } }
            waitFor(lines, head) { if (phone.activeLink()?.voiceState == "recording") "recording" else null }
            check(client.voiceData("rec-1", byteArrayOf(0, 0)))
            check(right.requestFromSnapshot() != null)
            waitFor(lines, head) { seen(lines).firstOrNull { it == "SESSION close" } }
            waitFor(lines, head) {
                if (coordinator.snapshot().phase == ControlCoordinator.Phase.FAILED) "blocked" else null
            }
            check(client.sendAction("keyboard.escape"))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT LEFT keyboard.escape" } }
            check(seen(lines).none { it.startsWith("INPUT RIGHT") }) { dump(lines, root, head, python) }
            process.outputStream.write("RELEASE\n".toByteArray())
            process.outputStream.flush()
            waitFor(lines, head) { seen(lines).firstOrNull { it.startsWith("RELEASED") } }
            val switchDeadline = System.currentTimeMillis() + 8_000
            var switched = coordinator.snapshot().active?.computerId == "020202020202"
            var requestedAgain = false
            while (!switched && System.currentTimeMillis() < switchDeadline) {
                val phase = coordinator.snapshot().phase
                if (coordinator.snapshot().active?.computerId == "020202020202") {
                    switched = true
                } else if (!requestedAgain && phase != ControlCoordinator.Phase.COMMITTING && right.session.observedState == "idle") {
                    requestedAgain = right.requestFromSnapshot() != null
                }
                if (!switched) Thread.sleep(40)
            }
            check(switched) {
                "state=${right.session.observedState} phase=${coordinator.snapshot().phase}\n${dump(lines, root, head, python)}"
            }
            check(client.sendAction("keyboard.tab"))
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT RIGHT keyboard.tab" } }
            val previous = coordinator.snapshot().active
            val oldRight = sockets[1]
            var renewed: V2Phone.Link? = null
            phone.beforeCommit = {
                phone.setInputEnabled(false)
                renewed = connect(phone, sockets, ports[1], "020202020202")
            }
            client.sendAction("keyboard.escape")
            Thread.sleep(400)
            check(seen(lines).none { it == "INPUT RIGHT keyboard.escape" }) { dump(lines, root, head, python) }
            oldRight.close()
            check(renewed?.awaitReady(8_000) == true) { dump(lines, root, head, python) }
            phone.setInputEnabled(true)
            var acquired = false
            repeat(3) {
                if (acquired) return@repeat
                renewed?.requestFromSnapshot()
                val deadline = System.currentTimeMillis() + 3_000
                while (!acquired && System.currentTimeMillis() < deadline) {
                    if (coordinator.snapshot().active?.generation == renewed?.generation) acquired = true
                    else Thread.sleep(40)
                }
            }
            check(acquired) { dump(lines, root, head, python) }
            phone.beforeCommit = null
            check(client.sendAction("keyboard.enter")) { dump(lines, root, head, python) }
            waitFor(lines, head) { seen(lines).firstOrNull { it == "INPUT RIGHT keyboard.enter" } }
            check(coordinator.snapshot().active?.generation == renewed?.generation)
        } finally {
            try {
                process.outputStream.write("STOP\n".toByteArray())
                process.outputStream.flush()
            } catch (_: Exception) {
            }
            sockets.forEach { runCatching { it.close() } }
            process.destroy()
        }
    }

    @Test fun busyDecisionsCancelAndExpire() {
        val root = checkoutRoot()
        val head = gitHead(root)
        val python = pythonCommand(root)
        val process = ProcessBuilder(python + File(root, "apps/windows/rc003/tests/handoff_pair_server.py").absolutePath)
            .redirectErrorStream(true)
            .apply {
                environment()["PYTHONPATH"] = File(root, "apps/windows/rc003/src").absolutePath
                environment()["PYTHONUTF8"] = "1"
            }
            .start()
        val lines = Collections.synchronizedList(mutableListOf<String>())
        Thread({ process.inputStream.bufferedReader().forEachLine { lines.add(it) } }, "pair-busy").start()
        val sockets = mutableListOf<Socket>()
        fun exchange(command: String, matches: (String) -> Boolean): String {
            val start = lines.size
            process.outputStream.write("$command\n".toByteArray(Charsets.UTF_8))
            process.outputStream.flush()
            return waitFor(lines, head, "$command response") {
                seen(lines).drop(start).firstOrNull(matches)
            }
        }
        fun connectObserved(phone: V2Phone, port: String): Pair<V2Phone.Link, DeletionTransport> {
            val socket = Socket("127.0.0.1", port.toInt())
            sockets += socket
            val transport = DeletionTransport(socket)
            return phone.open(transport.input, transport.output, "010101010101") to transport
        }
        try {
            val ready = waitFor(lines, head, "fixture listeners") { seen(lines).firstOrNull { it.startsWith("READY ") } }
            val ports = ready.removePrefix("READY ").split(" ")
            val owner = ControlCoordinator { 0L }
            val ownerPhone = V2Phone(owner)
            val (left, ownerWire) = connectObserved(ownerPhone, ports[0])
            check(left.awaitReady(8_000))
            waitFor(lines, head, "owner admission") { if (left.session.observedAdmission != 0) "seen" else null }
            check(left.requestFromSnapshot() != null)
            waitFor(lines, head, "initial owner") { if (owner.snapshot().active != null) "owned" else null }
            val other = ControlCoordinator { 0L }
            val otherPhone = V2Phone(other)
            val (second, requesterWire) = connectObserved(otherPhone, ports[2])
            check(second.awaitReady(8_000))
            waitFor(lines, head, "second phone observes busy") { if (second.session.observedState == "busy") "busy" else null }
            check(second.requestFromSnapshot() != null)
            val rejected = other.snapshot().requestId
            check(rejected != null)
            waitFor(lines, head, "rejectable request $rejected") {
                seen(lines).firstOrNull { it == "REQUEST $rejected awaiting_confirm" }
            }
            check(exchange("REJECT $rejected") { it.startsWith("DECIDED reject ") } == "DECIDED reject rejected")
            waitFor(lines, head, "phone receives rejection for $rejected") {
                if (other.snapshot().phase == ControlCoordinator.Phase.REJECTED) "rejected" else null
            }
            check(owner.snapshot().active?.computerId == "010101010101")
            check(second.requestFromSnapshot() != null)
            val cancelled = checkNotNull(other.snapshot().requestId)
            waitFor(lines, head, "cancellable request $cancelled") {
                seen(lines).firstOrNull { it == "REQUEST $cancelled awaiting_confirm" }
            }
            check(otherPhone.cancelRequest())
            check(other.snapshot().phase == ControlCoordinator.Phase.CANCELLED)
            waitFor(lines, head, "fixture receives cancellation for $cancelled") {
                seen(lines).firstOrNull { it == "PHONE_DECISION 010101010101 $cancelled cancel" }
            }
            ownerPhone.setInputEnabled(true)
            check(ownerPhone.voiceStart("keep-rec", "general"))
            waitFor(lines, head, "recording hold starts") { seen(lines).firstOrNull { it == "SESSION prepare" } }
            waitFor(lines, head, "second phone observes busy during recording") {
                if (second.session.observedState == "busy") "busy" else null
            }
            check(second.requestFromSnapshot() != null)
            val expiring = checkNotNull(other.snapshot().requestId)
            waitFor(lines, head, "expiring request $expiring is armed") {
                seen(lines).firstOrNull { it == "REQUEST $expiring awaiting_confirm" }
            }
            // The fixture clock advances independently of the phone writers.
            // Keep both TCP leases live while driving the request to its deadline.
            repeat(40) { step ->
                val ownerPongs = ownerWire.pongs
                val requesterPongs = requesterWire.pongs
                waitFor(lines, head, "both heartbeats before expiry step ${step + 1}") {
                    if (ownerWire.pongs > ownerPongs && requesterWire.pongs > requesterPongs) "renewed" else null
                }
                exchange("STEP 0.5") { it.startsWith("STEPPED ") }
            }
            waitFor(lines, head, "phone receives expiry for $expiring") {
                val phase = other.snapshot().phase
                if (phase == ControlCoordinator.Phase.EXPIRED) "expired" else null
            }
            check(other.snapshot().phase == ControlCoordinator.Phase.EXPIRED) {
                "phase=${other.snapshot().phase}\n${dump(lines, root, head, python)}"
            }
            check(owner.snapshot().active?.computerId == "010101010101")
            check(seen(lines).none { it == "SESSION close" }) { dump(lines, root, head, python) }
            ownerPhone.voiceCancel("keep-rec")
            check(exchange("RELEASE") { it.startsWith("RELEASED ") } == "RELEASED open=0")
            check(second.requestFromSnapshot() != null)
            val approved = other.snapshot().requestId
            check(approved != null)
            waitFor(lines, head, "approvable request $approved") {
                seen(lines).firstOrNull { it == "REQUEST $approved awaiting_confirm" }
            }
            val decision = exchange("WINDOW accept $approved") { it.startsWith("WINDOW accept ") }
            check(decision != "WINDOW accept awaiting_confirm" && decision != "WINDOW accept missing") { decision }
            check(exchange("RELEASE") { it.startsWith("RELEASED ") } == "RELEASED open=0")
            waitFor(lines, head, "phone commits $approved", timeoutMs = 8_000) {
                if (other.snapshot().phase == ControlCoordinator.Phase.COMMITTED) "committed" else null
            }
            val committed = other.snapshot()
            check(committed.phase == ControlCoordinator.Phase.COMMITTED) {
                "phase=${committed.phase} code=${committed.code}\n${dump(lines, root, head, python)}"
            }
            otherPhone.setInputEnabled(true)
            check(otherPhone.sendAction("keyboard.tab"))
            waitFor(lines, head, "new owner input") { seen(lines).firstOrNull { it == "INPUT LEFT keyboard.tab" } }
            ownerPhone.setInputEnabled(true)
            check(!ownerPhone.sendAction("keyboard.enter"))
        } finally {
            runCatching {
                process.outputStream.write("STOP\n".toByteArray())
                process.outputStream.flush()
            }
            sockets.forEach { runCatching { it.close() } }
            process.destroy()
        }
    }

    @Test fun heartbeatDoesNotPassAControlFrameQueuedAfterAnEmptyRead() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        val server = ServerSocket(0)
        val socket = Socket("127.0.0.1", server.localPort)
        val accepted = server.accept()
        val link = phone.open(socket.getInputStream(), socket.getOutputStream(), "010101010101")
        val remoteIn = accepted.getInputStream()
        val remoteOut = accepted.getOutputStream()
        val hello = readFrame(remoteIn)
        check(hello.contains("\"type\":\"hello\""))
        writeFrame(
            remoteOut,
            """{"v":2,"type":"ready","session":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","computerId":"010101010101","displayName":"Desk","controlEpoch":0,"active":false,"admission":"accepting","admissionVersion":1,"profile":{},"capabilities":{}}""",
        )
        check(link.awaitReady(3_000))
        phone.beforeHeartbeat = {
            link.session.enqueuePending("control_sync")
        }
        val frames = mutableListOf<String>()
        val deadline = System.currentTimeMillis() + 3_000
        while (System.currentTimeMillis() < deadline && frames.none { it.contains("\"type\":\"ping\"") }) {
            frames += readFrame(remoteIn)
        }
        val syncAt = frames.indexOfFirst { it.contains("\"type\":\"control_sync\"") }
        val pingAt = if (syncAt < 0) -1 else (syncAt + 1 until frames.size).firstOrNull { frames[it].contains("\"type\":\"ping\"") } ?: -1
        check(syncAt >= 0 && pingAt > syncAt) { frames.toString() }
        val syncSeq = Regex("\"seq\":(\\d+)").find(frames[syncAt])!!.groupValues[1].toInt()
        val pingSeq = Regex("\"seq\":(\\d+)").find(frames[pingAt])!!.groupValues[1].toInt()
        check(pingSeq == syncSeq + 1) { frames.toString() }
        socket.close()
        accepted.close()
        server.close()
    }

    private fun connect(phone: V2Phone, sockets: MutableList<Socket>, port: String, hinted: String): V2Phone.Link {
        val socket = Socket("127.0.0.1", port.toInt())
        sockets += socket
        return phone.open(socket.getInputStream(), socket.getOutputStream(), hinted)
    }

    private fun checkoutRoot(): File {
        var dir = File(System.getProperty("user.dir") ?: "").absoluteFile
        repeat(8) {
            if (File(dir, "apps/windows/rc003/tests/handoff_pair_server.py").isFile) return dir
            dir = dir.parentFile ?: return dir
        }
        error("checkout not found from ${System.getProperty("user.dir")}")
    }

    private fun gitHead(root: File): String = ProcessBuilder("git", "-C", root.absolutePath, "rev-parse", "HEAD")
        .redirectErrorStream(true)
        .start()
        .inputStream.bufferedReader().readText().trim()

    private fun pythonCommand(root: File): List<String> {
        val override = System.getenv("BUTTONPOINT_PYTHON")?.takeIf { it.isNotBlank() }
            ?: System.getenv("CLICKPILOT_PYTHON")?.takeIf { it.isNotBlank() }
        if (override != null) return listOf(override)
        if (!System.getProperty("os.name").orEmpty().startsWith("Windows", ignoreCase = true)) return listOf("python3")
        val local = File(root, "apps/windows/rc003/.venv/Scripts/python.exe")
        if (local.isFile) return listOf(local.absolutePath)
        return listOf("py", "-3.12")
    }

    private fun waitFor(
        lines: List<String>,
        head: String = "",
        checkpoint: String = "fixture response",
        timeoutMs: Long = 12_000,
        probe: () -> String?,
    ): String {
        val start = System.nanoTime()
        while (System.nanoTime() - start < TimeUnit.MILLISECONDS.toNanos(timeoutMs)) {
            val found = probe()
            if (found != null) return found
            Thread.sleep(30)
        }
        error("Timed out waiting for $checkpoint after ${timeoutMs}ms\n${dump(lines, checkoutRoot(), head, emptyList())}")
    }

    private fun seen(lines: List<String>): List<String> = synchronized(lines) { ArrayList(lines) }

    private fun dump(lines: List<String>, root: File, head: String, python: List<String>): String =
        "root=$root\nhead=$head\npython=$python\n" + seen(lines).joinToString("\n")

    private fun readFrame(input: java.io.InputStream): String {
        val lengthBytes = ByteArray(4)
        var offset = 0
        while (offset < 4) {
            val count = input.read(lengthBytes, offset, 4 - offset)
            if (count < 0) error("eof")
            offset += count
        }
        val length = java.nio.ByteBuffer.wrap(lengthBytes).int
        val body = ByteArray(length)
        offset = 0
        while (offset < length) {
            val count = input.read(body, offset, length - offset)
            if (count < 0) error("eof")
            offset += count
        }
        return body.toString(Charsets.UTF_8)
    }

    private fun writeFrame(output: java.io.OutputStream, json: String) {
        val bytes = json.toByteArray(Charsets.UTF_8)
        output.write(java.nio.ByteBuffer.allocate(4 + bytes.size).putInt(bytes.size).put(bytes).array())
        output.flush()
    }
}
