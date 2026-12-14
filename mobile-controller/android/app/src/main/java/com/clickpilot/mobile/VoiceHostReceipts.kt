package com.clickpilot.mobile

import org.json.JSONObject
import java.io.File

/**
 * The page and the service share this receipt check. It starts [PcmCapture]
 * only for the request and connection generation that are current.
 */
internal object VoiceHostReceipts {
    fun matches(
        message: JSONObject,
        request: String?,
        foreground: Boolean,
        ready: Boolean,
        waiting: Boolean,
        busy: Boolean,
        activeGeneration: Int?,
    ): Boolean {
        if (request == null || message.optString("request") != request || !foreground || !ready || !waiting || busy) {
            return false
        }
        if (message.has("connectionGeneration") && activeGeneration != null &&
            message.optInt("connectionGeneration") != activeGeneration) return false
        val computer = message.optString("computerId")
        return computer.isEmpty() || computer.length == 12
    }

    fun onReady(
        message: JSONObject,
        client: BluetoothClient,
        capture: PcmCapture,
        request: String?,
        foreground: Boolean,
        ready: Boolean,
        waiting: Boolean,
        activeGeneration: Int?,
        onStarted: () -> Unit,
        onFrame: (ByteArray) -> Boolean,
        onEnded: (String?, VoiceEndSummary?) -> Unit,
        preciseCutoff: Boolean,
        fixedQaFile: File?,
        timing: FixedSourceTiming?,
        releasedAtNanos: Long?,
    ): Boolean {
        if (!matches(message, request, foreground, ready, waiting, capture.isBusy(), activeGeneration)) return false
        if (client.pendingVoiceRequest() != request) return false
        return capture.start(
            onStarted, onFrame, onEnded, preciseCutoff, fixedQaFile, timing, releasedAtNanos,
        )
    }
}
