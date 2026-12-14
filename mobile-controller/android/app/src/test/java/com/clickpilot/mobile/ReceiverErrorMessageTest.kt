package com.clickpilot.mobile

import android.app.Application
import android.content.res.Configuration
import android.os.LocaleList
import org.json.JSONObject
import org.junit.Assert.assertEquals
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
