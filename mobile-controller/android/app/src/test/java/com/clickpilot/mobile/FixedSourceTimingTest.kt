package com.clickpilot.mobile

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FixedSourceTimingTest {
    @get:Rule val temporary = TemporaryFolder()

    @Test fun overflowMarksEvidenceIncompleteAndKeepsActualCutoffAndTail() {
        val trace = FixedSourceTiming(temporary.root)
        repeat(18_000) { trace.mark('P', it, it * 320, it.toLong()) }
        trace.mark('L', 0, 0, 20_001)
        trace.mark('T', 55, 80, 20_002, 20_003)
        repeat(120) { trace.mark('Q', it, it * 320, 21_000L + it) }
        trace.mark('U', 1, 80, 22_000, 22_001)
        trace.mark('E', 0, 0, 22_004)
        trace.mark('E', 1, 0, 22_004, 22_005)
        trace.finish("completed")
        trace.mark('C', 0, 0, 22_006)

        val lines = traces(1).single().readLines()
        val data = lines.filter { it.contains('\t') }.drop(1)
        assertTrue(data.size <= 18_000)
        assertEquals("# incomplete dropped_rows=${18_125 - data.size}", lines[lines.lastIndex - 1])
        assertEquals("# completed", lines.last())
        assertEquals(listOf("L\t0\t0\t20001\t0", "T\t55\t80\t20002\t20003"),
            data.filter { it.startsWith("L\t") || it.startsWith("T\t") })
        assertEquals(listOf("Q\t119\t38080\t21119\t0", "U\t1\t80\t22000\t22001",
            "E\t0\t0\t22004\t0", "E\t1\t0\t22004\t22005"), data.takeLast(4))
    }

    @Test fun terminalAttemptsExportSeparateSnapshotsAndIgnoreLateEvents() {
        val reasons = listOf("completed", "host_error", "cancelled")
        reasons.forEachIndexed { index, reason ->
            val trace = FixedSourceTiming(temporary.root)
            trace.mark('Q', index, index * 320, 1L)
            trace.finish(reason)
            trace.mark('W', index, index * 320, 2L, 3L)
            trace.finish("connection_closed")
        }

        val files = traces(reasons.size)
        val rowsByReason = files.map { it.readLines() }.associate { it.last() to it }
        reasons.forEachIndexed { index, reason ->
            assertEquals(listOf("stage\tframe\tsample_offset\tstart_ns\tend_ns",
                "Q\t$index\t${index * 320}\t1\t0", "# $reason"), rowsByReason["# $reason"])
        }
    }

    private fun traces(count: Int): Array<out File> {
        val deadline = System.nanoTime() + 2_000_000_000L
        while (temporary.root.listFiles { file -> file.extension == "tsv" }.orEmpty().size < count
            && System.nanoTime() < deadline) Thread.sleep(5)
        val files = temporary.root.listFiles().orEmpty()
        assertEquals(count, files.size)
        assertTrue(files.all { it.extension == "tsv" })
        return files
    }
}
