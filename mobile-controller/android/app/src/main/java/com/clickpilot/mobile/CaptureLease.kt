package com.clickpilot.mobile

import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Each Activity can cancel only its own capture. All Activities share the microphone slot. */
internal class CaptureLease(private val slot: AtomicReference<AtomicBoolean?> = processSlot) {
    private companion object {
        val processSlot = AtomicReference<AtomicBoolean?>()
    }

    private var owned: AtomicBoolean? = null

    fun isBusy(): Boolean = slot.get() != null

    @Synchronized fun acquire(): AtomicBoolean? {
        val stop = AtomicBoolean(false)
        if (!slot.compareAndSet(null, stop)) return null
        owned = stop
        return stop
    }

    @Synchronized fun cancel() { owned?.set(true) }

    @Synchronized fun finish(stop: AtomicBoolean, released: Boolean) {
        if (owned !== stop) return
        owned = null
        // An unconfirmed hardware release keeps the slot unavailable until process exit.
        if (released) slot.compareAndSet(stop, null)
    }
}
