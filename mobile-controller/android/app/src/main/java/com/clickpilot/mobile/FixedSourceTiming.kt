package com.clickpilot.mobile

import android.util.Log
import java.io.File

/** Per-request, numeric QA trace. Never records PCM or the wire request ID. */
internal class FixedSourceTiming(directory: File) {
    private data class Row(
        val stage: Char, val frame: Int, val offset: Int, val start: Long, val end: Long, val order: Long,
    ) {
        fun boundaryKey(): Int? = when (stage) {
            'M', 'L', 'T', 'U', 'H', 'A' -> stage.code * 2
            'E', 'C' -> stage.code * 2 + if (frame == 1) 1 else 0
            else -> null
        }
    }
    private companion object {
        const val ROW_LIMIT = 18_000
        const val RECENT_ROWS = 32
        const val BOUNDARY_KEYS = 10
    }
    private val target = File(directory, "realtime-fixed-timing-${System.nanoTime()}.tsv")
    private val prefix = ArrayList<Row>()
    private val recent = ArrayDeque<Row>(RECENT_ROWS)
    private val boundaries = mutableMapOf<Int, Row>()
    private var total = 0L
    private var finished = false

    @Synchronized
    fun mark(stage: Char, frame: Int, offset: Int, start: Long, end: Long = 0L) {
        if (finished) return
        val row = Row(stage, frame, offset, start, end, total++)
        if (prefix.size < ROW_LIMIT - RECENT_ROWS - BOUNDARY_KEYS) {
            prefix.add(row)
            return
        }
        if (recent.size == RECENT_ROWS) {
            val oldest = recent.removeFirst()
            oldest.boundaryKey()?.let { boundaries[it] = oldest }
        }
        recent.addLast(row)
    }

    fun finish(reason: String) {
        val (snapshot, dropped) = synchronized(this) {
            if (finished) return
            finished = true
            val saved = prefix + (boundaries.values + recent).sortedBy { it.order }
            saved to total - saved.size
        }
        Thread({
            val temporary = File(target.path + ".tmp")
            try {
                temporary.bufferedWriter().use { writer ->
                    writer.write("stage\tframe\tsample_offset\tstart_ns\tend_ns\n")
                    for (row in snapshot) {
                        writer.write("${row.stage}\t${row.frame}\t${row.offset}\t${row.start}\t${row.end}\n")
                    }
                    if (dropped > 0) writer.write("# incomplete dropped_rows=$dropped\n")
                    writer.write("# ${reason}\n")
                }
                check(temporary.renameTo(target))
                Log.i("ButtonPointRealtimeQA", "trace_saved=${target.name} rows=${snapshot.size}")
            } catch (error: Exception) {
                temporary.delete()
                Log.w("ButtonPointRealtimeQA", "trace_export_failed=${error.javaClass.simpleName}")
            }
        }, "ButtonPoint-fixed-source-timing").start()
    }
}
