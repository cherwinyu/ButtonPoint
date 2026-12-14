package com.clickpilot.mobile

import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ProfileRevisionTest {
    private val enter = "keyboard.enter"
    private val remapped = mapOf(enter to "keyboard.paste")

    @Test fun delayedGetCannotReenableSendAfterSavingNewBindings() {
        val cached = requireNotNull(RemoteProfile().receive(7, emptyMap()))
        assertTrue(cached.permitsLiteral(enter))
        val pending = cached.awaitingSave()
        assertFalse(pending.permitsLiteral(enter))
        assertNull(pending.receive(7, emptyMap()))
        val confirmed = requireNotNull(pending.receive(8, remapped))
        assertFalse(confirmed.permitsLiteral(enter))
        assertNull(confirmed.receive(7, emptyMap()))
    }

    @Test fun refreshDuringSaveStillWaitsForNewRevision() {
        val cached = requireNotNull(RemoteProfile().receive(3, remapped))
        val refreshing = cached.awaitingSave().awaitingRefresh()
        assertNull(refreshing.receive(3, emptyMap()))
        assertTrue(requireNotNull(refreshing.receive(4, emptyMap())).permitsLiteral(enter))
    }

    @Test fun freshSessionCanStartAtZeroAndRefreshAcceptsUnchangedRevision() {
        val blank = RemoteProfile()
        assertFalse(blank.permitsLiteral(enter))
        assertNull(blank.receive(-1, emptyMap()))
        val first = requireNotNull(blank.receive(0, emptyMap()))
        val refreshing = first.awaitingRefresh()
        assertFalse(refreshing.permitsLiteral(enter))
        assertTrue(requireNotNull(refreshing.receive(0, emptyMap())).permitsLiteral(enter))
    }
}
