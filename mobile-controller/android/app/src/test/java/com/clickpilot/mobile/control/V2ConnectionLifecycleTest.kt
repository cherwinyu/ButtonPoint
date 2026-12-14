package com.clickpilot.mobile.control

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.nio.ByteBuffer
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit.SECONDS
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

class V2ConnectionLifecycleTest {
    @Test fun closeAllWakesUnreadyReadAndBlockedWrite() {
        val phone = V2Phone(ControlCoordinator { 0L })
        val blocked = Transport(ready = false, blockWrites = true)
        try {
            val link = phone.open(blocked.input, blocked.output, COMPUTER)
            assertTrue(blocked.readStarted.await(3, SECONDS))
            assertTrue(blocked.writeStarted.await(3, SECONDS))
            phone.closeAll()
            assertFalse(link.awaitReady(20))
            blocked.assertReleased()
            assertNull(phone.linkFor(COMPUTER))
        } finally {
            blocked.forceRelease()
            phone.closeAll()
        }
    }

    @Test fun repeatedReplacementReleasesEachTransportAndKeepsOtherComputerOnline() {
        val coordinator = ControlCoordinator { 0L }
        val phone = V2Phone(coordinator)
        val opened = mutableListOf<Transport>()
        fun open(computer: String, blockWrites: Boolean): Pair<Transport, V2Phone.Link> {
            val transport = Transport(computer, blockWrites = blockWrites)
            opened += transport
            val link = phone.open(transport.input, transport.output, computer)
            assertTrue(link.awaitReady(3_000))
            assertTrue(transport.readStarted.await(3, SECONDS))
            assertTrue(transport.writeStarted.await(3, SECONDS))
            return transport to link
        }

        try {
            val (standby, standbyLink) = open(STANDBY, false)
            var (old, link) = open(COMPUTER, true)
            val request = coordinator.request(COMPUTER, "idle").requestId!!
            coordinator.receiveCommit(request, 7, COMPUTER)
            coordinator.markLocalReady()
            coordinator.receiveComputerReady(request, 7)

            repeat(100) {
                val (replacement, next) = open(COMPUTER, true)
                coordinator.adoptConnection(COMPUTER, 7, next.generation)
                old.assertReleased()
                assertEquals(next.generation, coordinator.snapshot().active?.generation)
                assertEquals(next.generation, phone.activeLink()?.generation)
                assertEquals(standbyLink, phone.linkFor(STANDBY))
                assertEquals(0, standby.inputCloses.get())
                old = replacement
                link = next
            }

            phone.closeAll()
            old.assertReleased()
            standby.assertReleased()
            assertFalse(link.awaitReady(20))
            assertNull(phone.linkFor(COMPUTER))
            assertNull(phone.linkFor(STANDBY))
            assertNull(coordinator.snapshot().active)
        } finally {
            opened.forEach { it.forceRelease() }
            phone.closeAll()
        }
    }

    @Test fun oldPhoneFactoryCloseCannotClearTheNewTransportGeneration() {
        val coordinator = ControlCoordinator { 0L }
        val oldPhone = V2Phone(coordinator)
        val newPhone = V2Phone(coordinator)
        val previous = Transport(blockWrites = false)
        val replacement = Transport(blockWrites = false)
        try {
            val old = oldPhone.open(previous.input, previous.output, COMPUTER)
            assertTrue(old.awaitReady(3_000))
            val request = coordinator.request(COMPUTER, "idle").requestId!!
            coordinator.receiveCommit(request, 7, COMPUTER)
            coordinator.markLocalReady()
            coordinator.receiveComputerReady(request, 7)
            val next = newPhone.open(replacement.input, replacement.output, COMPUTER)
            assertTrue(next.awaitReady(3_000))
            coordinator.adoptConnection(COMPUTER, 7, next.generation)
            assertTrue(next.generation > old.generation)
            assertTrue(previous.readStarted.await(3, SECONDS))
            assertTrue(previous.writeStarted.await(3, SECONDS))
            oldPhone.closeAll()
            previous.assertReleased()
            assertEquals(next, newPhone.activeLink())
        } finally {
            oldPhone.closeAll()
            newPhone.closeAll()
        }
    }

    private class Transport(
        computer: String = COMPUTER,
        ready: Boolean = true,
        private val blockWrites: Boolean,
    ) {
        private val json = """{"v":2,"type":"ready","session":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","computerId":"$computer","displayName":"Desk","controlEpoch":0,"active":false,"admission":"accepting","admissionVersion":1,"profile":{},"capabilities":{}}"""
            .toByteArray()
        private val readyFrame = if (ready) ByteBuffer.allocate(4 + json.size).apply { putInt(json.size); put(json); flip() } else
            ByteBuffer.allocate(0)
        private val inputClosed = CountDownLatch(1)
        private val outputClosed = CountDownLatch(1)
        val readStarted = CountDownLatch(1)
        val writeStarted = CountDownLatch(1)
        private val reader = AtomicReference<Thread>()
        private val writer = AtomicReference<Thread>()
        val inputCloses = AtomicInteger()
        private val outputCloses = AtomicInteger()

        val input = object : InputStream() {
            override fun read(): Int {
                if (readyFrame.hasRemaining()) return readyFrame.get().toInt() and 0xff
                reader.set(Thread.currentThread())
                readStarted.countDown()
                inputClosed.await()
                return -1
            }

            override fun read(b: ByteArray, off: Int, len: Int): Int {
                val count = minOf(readyFrame.remaining(), len)
                if (count == 0) return read()
                readyFrame.get(b, off, count)
                return count
            }

            override fun close() {
                inputCloses.incrementAndGet()
                inputClosed.countDown()
            }
        }

        val output = object : OutputStream() {
            override fun write(value: Int) = write(byteArrayOf(value.toByte()))

            override fun write(bytes: ByteArray) {
                writer.set(Thread.currentThread())
                writeStarted.countDown()
                if (blockWrites) {
                    outputClosed.await()
                    throw IOException("closed")
                }
            }

            override fun close() {
                outputCloses.incrementAndGet()
                outputClosed.countDown()
            }
        }

        fun assertReleased() {
            reader.get()?.join(3_000)
            writer.get()?.join(3_000)
            assertFalse(reader.get().isAlive)
            assertFalse(writer.get().isAlive)
            assertEquals(1, inputCloses.get())
            assertEquals(1, outputCloses.get())
        }

        fun forceRelease() {
            inputClosed.countDown()
            outputClosed.countDown()
        }
    }

    private companion object {
        const val COMPUTER = "AABBCCDDEE01"
        const val STANDBY = "AABBCCDDEE02"
    }
}
