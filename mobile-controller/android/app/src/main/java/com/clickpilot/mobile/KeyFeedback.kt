package com.clickpilot.mobile

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Build
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.Settings

internal enum class FeedbackStrength(val durationMs: Long, val amplitude: Int) {
    LIGHT(16, 85), SOFT(22, 120), MEDIUM(28, 160), FIRM(36, 206), STRONG(45, 255);

    companion object {
        fun fromPreference(name: String?) = entries.firstOrNull { it.name == name } ?: MEDIUM
    }
}

internal class KeyFeedback(private val context: Context) {
    private var tone: ToneGenerator? = null
    private var toneLevel = 0

    @Suppress("DEPRECATION")
    fun vibrate(strength: FeedbackStrength) {
        if (Settings.System.getInt(context.contentResolver, Settings.System.HAPTIC_FEEDBACK_ENABLED, 1) == 0) return
        val vibrator = if (Build.VERSION.SDK_INT >= 31)
            context.getSystemService(VibratorManager::class.java)?.defaultVibrator
        else context.getSystemService(Vibrator::class.java)
        if (vibrator == null || !vibrator.hasVibrator()) return
        val amplitude = if (vibrator.hasAmplitudeControl()) strength.amplitude else VibrationEffect.DEFAULT_AMPLITUDE
        val effect = VibrationEffect.createOneShot(strength.durationMs, amplitude)
        if (Build.VERSION.SDK_INT >= 33) {
            vibrator.vibrate(effect, VibrationAttributes.createForUsage(VibrationAttributes.USAGE_TOUCH))
        } else {
            val attributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION).build()
            vibrator.vibrate(effect, attributes)
        }
    }

    fun playClick(level: Int = 5) {
        val audio = context.getSystemService(AudioManager::class.java) ?: return
        if (audio.ringerMode != AudioManager.RINGER_MODE_NORMAL || audio.getStreamVolume(AudioManager.STREAM_RING) == 0) return
        try {
            val selected = level.coerceIn(1, 5)
            if (selected != toneLevel) close()
            val player = tone ?: ToneGenerator(AudioManager.STREAM_RING, selected * 20).also {
                tone = it
                toneLevel = selected
            }
            player.startTone(ToneGenerator.TONE_PROP_BEEP, 85)
        } catch (_: RuntimeException) {
            // The audio server may be restarting; the next key can create a fresh player.
            close()
        }
    }

    fun close() {
        tone?.release()
        tone = null
    }
}
