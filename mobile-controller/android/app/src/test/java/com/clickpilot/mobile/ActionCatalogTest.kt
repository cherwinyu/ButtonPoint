package com.clickpilot.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [32])
class ActionCatalogTest {
    @Test fun bundledCatalogHasVersionOneAndUniqueIds() {
        val text = RuntimeEnvironment.getApplication().assets.open("action_catalog/actions.json")
            .bufferedReader().use { it.readText() }
        val ids = ActionCatalog.ids(text)
        assertEquals(ActionCatalog.VERSION, 1)
        assertTrue(ids.isNotEmpty())
        assertEquals(ids.size, ActionCatalog.load(text).size)
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectedWhenVersionIsMissingOrWrong() {
        ActionCatalog.load("""{"version":2,"actions":[{"id":"keyboard.enter","group":"keyboard"}]}""")
    }
}
