package com.clickpilot.mobile

import android.app.Application
import android.content.res.Configuration
import android.os.LocaleList
import com.clickpilot.mobile.control.ControlCoordinator
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [32])
class ReceiverErrorMessageTest {
    private val app: Application get() = RuntimeEnvironment.getApplication()

    private fun context(tag: String) = app.createConfigurationContext(
        Configuration(app.resources.configuration).apply { setLocales(LocaleList.forLanguageTags(tag)) }
    )

    @Test fun controlDenialsOfferLocalRecoveryWithoutDisplayingPeerText() {
        val english = context("en")
        val chinese = context("zh-Hans")
        for ((code, en, zh) in listOf(
            Triple("unauthorized", "Approve or resume", "授权或恢复"),
            Triple("capacity_exceeded", "Disconnect another phone", "断开另一部手机"),
            Triple("capability_insufficient", "Update both apps", "更新手机端和电脑端"),
        )) {
            val resource = controlConnectionErrorResource(code)
            assertTrue(english.getString(resource).contains(en))
            assertTrue(chinese.getString(resource).contains(zh))
        }
        assertEquals(R.string.control_connect_failed, controlConnectionErrorResource(""))
        assertEquals(R.string.control_connect_failed, controlConnectionErrorResource("unknown_peer_text"))
    }

    @Test fun currentAndLegacyTaskViewErrorsOfferRetryAndManualSwitching() {
        for (code in listOf("task_view_open_failed", "task_view_unavailable")) {
            val resource = receiverErrorResource(code)
            assertEquals("窗口列表未能打开。请重试，或在电脑上手动切换窗口。", context("zh-Hans").getString(resource))
            assertEquals("Task View could not open. Try again or switch windows manually on the computer.", context("en").getString(resource))
        }
    }

    @Test fun genericAndUnrecognizedCodesKeepTheReceiverReason() {
        for (code in listOf("action_unavailable", "unknown", "new_error")) {
            val resource = receiverErrorResource(code)
            assertEquals("电脑拒绝请求：$code", context("zh-Hans").getString(resource, code))
            assertEquals("The computer rejected the request: $code", context("en").getString(resource, code))
        }
    }

    @Test fun nextRecordingBlockedByPreviousDictationShowsRecoveryInBothLanguages() {
        val resource = voiceErrorResource("voice_barrier_unconfirmed")
        assertEquals("上一轮语音尚未确认。再次录音前，请先核对电脑上的原输入框，避免重复输入。", context("zh-Hans").getString(resource))
        assertEquals("The previous dictation is unconfirmed. Check its original text field on the computer before recording again to avoid duplicate text.", context("en").getString(resource))
        assertEquals(R.string.voice_unavailable, voiceErrorResource("unknown"))
    }

    @Test fun switchBlockedByPreviousDictationKeepsOldControlAndExplainsTheFailure() {
        val coordinator = ControlCoordinator { 0L }
        val oldComputer = "010101010101"
        val nextComputer = "020202020202"
        coordinator.connect(oldComputer, "old", 1)
        coordinator.connect(nextComputer, "next", 2)
        val initial = requireNotNull(coordinator.request(oldComputer, "idle").requestId)
        coordinator.receiveCommit(initial, 7, oldComputer)
        coordinator.markLocalReady()
        val active = requireNotNull(coordinator.receiveComputerReady(initial, 7).active)
        val pending = coordinator.request(nextComputer, "busy")
        assertNull(controlSwitchErrorResource(pending))
        val failed = coordinator.receiveResult(nextComputer, 2, requireNotNull(pending.requestId),
            "failed", "voice_barrier_unconfirmed")
        assertEquals(active, failed.active)
        val resource = requireNotNull(controlSwitchErrorResource(failed))
        assertEquals("上一轮语音尚未确认，控制未切换。请核对电脑上的原输入框，避免重复输入。", context("zh-Hans").getString(resource))
        assertEquals("Control did not switch because the previous dictation is unconfirmed. Check its original text field on the computer to avoid duplicate text.", context("en").getString(resource))
        assertNull(controlSwitchErrorResource(failed.copy(code = "handoff_failed")))
    }

    @Test fun catalogActionIdsResolveInBothLanguages() {
        val actions = app.assets.open("action_catalog/actions.json").bufferedReader().use {
            JSONObject(it.readText()).getJSONArray("actions")
        }
        val english = context("en")
        val chinese = context("zh-Hans")
        for (index in 0 until actions.length()) {
            val action = actions.getJSONObject(index)
            val resource = actionLabelResource(action.getString("id"))
            assertEquals(action.getString("label"), chinese.getString(resource))
            assertTrue(english.getString(resource).isNotBlank())
        }
    }
}
