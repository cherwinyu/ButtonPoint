package com.clickpilot.mobile.control

import org.json.JSONObject

/** Same field names as Windows protocol_v2. This object does not open a socket. */
object ControlProtocol {
    const val SERVICE_UUID = "f3a1c0de-7b64-4e2a-9d10-6c8b5a4e2107"
    const val V1_SERVICE_UUID = "34887e25-a743-4d02-84c3-19f19d8cca32"
    const val HELLO = """{"v":2,"type":"hello","role":"phone","proto":1,"capabilities":{"multi_online":true,"control_handoff":true,"control_epoch":true}}"""

    fun hello(acceptComputerRequests: Boolean = false): String =
        if (acceptComputerRequests) HELLO.dropLast(2) + ""","computer_initiated_control":true}}""" else HELLO

    fun isControlHello(message: String): Boolean =
        message == HELLO || message == hello(acceptComputerRequests = true)
}

/** A v1 ready has no computer. A v2 ready applies only to that computer and connection. */
internal object ReadyCapabilities {
    fun applies(message: JSONObject, activeComputerId: String?, activeGeneration: Int?): Boolean {
        if (message.optString("type") != "ready") return false
        val computer = message.optString("computerId")
        if (computer.isEmpty()) return true
        if (activeComputerId == null || computer != activeComputerId) return false
        if (!message.has("connectionGeneration") || activeGeneration == null) return true
        return message.optInt("connectionGeneration") == activeGeneration
    }
}
