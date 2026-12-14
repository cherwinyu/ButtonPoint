package com.clickpilot.mobile.control

/** Page, notification, and device list read this one snapshot. */
object ControlEntry {
    fun headline(snapshot: ControlCoordinator.Snapshot, language: String): String {
        val english = language.startsWith("en")
        val active = snapshot.active?.computerId
        if (snapshot.code == "peer_unreachable") {
            return if (english) "That computer has no control session" else "这台电脑还没有控制会话"
        }
        return when (snapshot.phase) {
            ControlCoordinator.Phase.COMMITTED -> if (english) {
                "Switched to ${active.orEmpty()}"
            } else {
                "已切换到 ${active.orEmpty()}"
            }
            ControlCoordinator.Phase.AWAITING, ControlCoordinator.Phase.PROCEEDING -> if (english) {
                "Waiting to switch. The previous control continues"
            } else {
                "正在等待切换。原控制继续"
            }
            ControlCoordinator.Phase.EXPIRED -> if (english) "The request timed out" else "申请已超时"
            ControlCoordinator.Phase.REJECTED -> if (english) "The request was declined" else "已拒绝"
            ControlCoordinator.Phase.CANCELLED -> if (english) "The request was cancelled" else "申请已取消"
            ControlCoordinator.Phase.FAILED -> if (english) "Switch failed. Syncing" else "切换未完成。正在同步"
            else -> if (active == null) {
                if (english) "No computer is active" else "当前没有控制中的电脑"
            } else if (english) {
                "Controlling $active"
            } else {
                "正在控制 $active"
            }
        }
    }
}
