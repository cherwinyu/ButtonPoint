package com.clickpilot.mobile

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Build
import android.os.VibrationAttributes
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.Settings
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowVibrator

// Robolectric records the effect segments but does not expose their amplitude as a public getter.
private class RecordedSegments : ShadowVibrator() {
    fun amplitude(): Float {
        val segment = vibrationEffectSegments.single()
        return segment.javaClass.getMethod("getAmplitude").invoke(segment) as Float
    }
}

// The built-in ToneGenerator shadow does not record the constructor's stream or volume.
@Implements(ToneGenerator::class)
class FeedbackToneShadow {
    companion object {
        val players = mutableListOf<Pair<Int, Int>>()
        val tones = mutableListOf<Pair<Int, Int>>()
        var released = 0
    }

    @Implementation
    fun __constructor__(stream: Int, volume: Int) { players.add(stream to volume) }

    @Implementation
    fun startTone(tone: Int, duration: Int): Boolean { tones.add(tone to duration); return true }

    @Implementation
    fun release() { released++ }
}

@Suppress("DEPRECATION")
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [26, 32, 35], shadows = [FeedbackToneShadow::class])
class KeyFeedbackTest {
    private val context: Context get() = RuntimeEnvironment.getApplication()

    @Before fun resetToneLog() {
        FeedbackToneShadow.players.clear()
        FeedbackToneShadow.tones.clear()
        FeedbackToneShadow.released = 0
    }

    private fun vibratorShadow(): ShadowVibrator {
        val device = if (Build.VERSION.SDK_INT >= 31)
            requireNotNull(context.getSystemService(VibratorManager::class.java)).defaultVibrator
        else requireNotNull(context.getSystemService(Vibrator::class.java))
        return shadowOf(device)
    }

    @Test fun allStrengthsUseTheirDurationAndSupportedAmplitude() {
        val vibrator = vibratorShadow()
        vibrator.setHasVibrator(true)
        Settings.System.putInt(context.contentResolver, Settings.System.HAPTIC_FEEDBACK_ENABLED, 1)
        val feedback = KeyFeedback(context)
        val durations = listOf(16L, 22L, 28L, 36L, 45L)
        val amplitudes = listOf(85, 120, 160, 206, 255)
        for (amplitudeControl in listOf(true, false)) {
            vibrator.setHasAmplitudeControl(amplitudeControl)
            for ((index, strength) in FeedbackStrength.entries.withIndex()) {
                feedback.vibrate(strength)
                assertTrue(vibrator.isVibrating)
                assertEquals(durations[index], vibrator.milliseconds)
                if (Build.VERSION.SDK_INT >= 31) {
                    val expected = if (amplitudeControl) amplitudes[index] / 255f else -1f
                    assertEquals(expected, RecordedSegments().amplitude(), .001f)
                }
                if (Build.VERSION.SDK_INT >= 33) {
                    val attributes = vibrator.vibrationAttributesFromLastVibration as VibrationAttributes
                    assertEquals(VibrationAttributes.USAGE_TOUCH, attributes.usage)
                } else if (Build.VERSION.SDK_INT < 31) {
                    assertEquals(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION, requireNotNull(vibrator.audioAttributesFromLastVibration).usage)
                }
            }
        }
    }

    @Test fun systemHapticsAndHardwareBothGateVibration() {
        val vibrator = vibratorShadow()
        vibrator.setHasVibrator(true)
        Settings.System.putInt(context.contentResolver, Settings.System.HAPTIC_FEEDBACK_ENABLED, 0)
        val feedback = KeyFeedback(context)
        feedback.vibrate(FeedbackStrength.STRONG)
        assertFalse(vibrator.isVibrating)
        Settings.System.putInt(context.contentResolver, Settings.System.HAPTIC_FEEDBACK_ENABLED, 1)
        vibrator.setHasVibrator(false)
        feedback.vibrate(FeedbackStrength.STRONG)
        assertFalse(vibrator.isVibrating)
    }

    @Test fun silentVibrateAndZeroRingVolumeSuppressClicksEvenWithMediaVolume() {
        val audio = requireNotNull(context.getSystemService(AudioManager::class.java))
        val feedback = KeyFeedback(context)
        audio.setStreamVolume(AudioManager.STREAM_MUSIC, 5, 0)
        audio.setStreamVolume(AudioManager.STREAM_RING, 3, 0)
        for (mode in listOf(AudioManager.RINGER_MODE_SILENT, AudioManager.RINGER_MODE_VIBRATE)) {
            audio.ringerMode = mode
            assertEquals(mode, audio.ringerMode)
            feedback.playClick()
        }
        audio.ringerMode = AudioManager.RINGER_MODE_NORMAL
        audio.setStreamVolume(AudioManager.STREAM_RING, 0, 0)
        feedback.playClick()
        assertTrue(FeedbackToneShadow.players.isEmpty())
        assertTrue(FeedbackToneShadow.tones.isEmpty())
    }

    @Test fun clicksUseRingStreamAndReusePlayerUntilClosed() {
        val audio = requireNotNull(context.getSystemService(AudioManager::class.java))
        audio.ringerMode = AudioManager.RINGER_MODE_NORMAL
        audio.setStreamVolume(AudioManager.STREAM_MUSIC, 0, 0)
        audio.setStreamVolume(AudioManager.STREAM_RING, 3, 0)
        val feedback = KeyFeedback(context)
        feedback.playClick()
        feedback.playClick()
        assertEquals(listOf(AudioManager.STREAM_RING to ToneGenerator.MAX_VOLUME), FeedbackToneShadow.players)
        assertEquals(List(2) { ToneGenerator.TONE_PROP_BEEP to 85 }, FeedbackToneShadow.tones)
        feedback.close()
        feedback.close()
        assertEquals(1, FeedbackToneShadow.released)
        feedback.playClick()
        assertEquals(2, FeedbackToneShadow.players.size)
        feedback.close()
    }

    @Test fun fiveSoundLevelsScaleThePlayerAndLeaveSystemVolumesAlone() {
        val audio = requireNotNull(context.getSystemService(AudioManager::class.java))
        audio.ringerMode = AudioManager.RINGER_MODE_NORMAL
        audio.setStreamVolume(AudioManager.STREAM_RING, 3, 0)
        audio.setStreamVolume(AudioManager.STREAM_MUSIC, 1, 0)
        val ring = audio.getStreamVolume(AudioManager.STREAM_RING)
        val media = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
        val feedback = KeyFeedback(context)
        for (level in listOf(-3, 1, 2, 3, 4, 5, 9)) feedback.playClick(level)
        assertEquals(listOf(20, 40, 60, 80, 100).map { AudioManager.STREAM_RING to it }, FeedbackToneShadow.players)
        assertEquals(4, FeedbackToneShadow.released)
        assertEquals(List(7) { ToneGenerator.TONE_PROP_BEEP to 85 }, FeedbackToneShadow.tones)
        assertEquals(ring, audio.getStreamVolume(AudioManager.STREAM_RING))
        assertEquals(media, audio.getStreamVolume(AudioManager.STREAM_MUSIC))
        feedback.close()
        assertEquals(5, FeedbackToneShadow.released)
    }

    @Test fun savedStrengthNamesAndMissingPreferencesResolve() {
        val levels = listOf("LIGHT", "SOFT", "MEDIUM", "FIRM", "STRONG")
        assertEquals(levels, FeedbackStrength.entries.map { it.name })
        for ((index, name) in levels.withIndex()) {
            assertEquals(index + 1, FeedbackStrength.fromPreference(name).ordinal + 1)
        }
        // Existing three-level preferences retain the old light, medium, and strong profiles.
        for ((name, level) in mapOf("LIGHT" to 1, "MEDIUM" to 3, "STRONG" to 5)) {
            assertEquals(level, FeedbackStrength.fromPreference(name).ordinal + 1)
        }
        for (invalid in listOf(null, "", "obsolete", "0", "6")) {
            assertEquals(FeedbackStrength.MEDIUM, FeedbackStrength.fromPreference(invalid))
        }
    }
}
