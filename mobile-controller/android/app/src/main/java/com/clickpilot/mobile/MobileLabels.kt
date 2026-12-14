package com.clickpilot.mobile

internal enum class VoiceState(val label: Int) {
    IDLE(R.string.voice_idle),
    CANCELING(R.string.voice_canceling),
    WAITING(R.string.voice_waiting),
    STARTING(R.string.voice_starting),
    RECORDING(R.string.voice_recording),
    FINISHING(R.string.voice_finishing),
    STOPPING(R.string.voice_stopping)
}

internal fun actionLabelResource(id: String): Int = when (id) {
    "pointer.move.up" -> R.string.action_pointer_move_up
    "pointer.move.down" -> R.string.action_pointer_move_down
    "pointer.move.left" -> R.string.action_pointer_move_left
    "pointer.move.right" -> R.string.action_pointer_move_right
    "pointer.click.left" -> R.string.action_pointer_click_left
    "pointer.click.middle" -> R.string.action_pointer_click_middle
    "pointer.click.right" -> R.string.action_pointer_click_right
    "keyboard.arrow.up" -> R.string.action_keyboard_arrow_up
    "keyboard.arrow.down" -> R.string.action_keyboard_arrow_down
    "keyboard.arrow.left" -> R.string.action_keyboard_arrow_left
    "keyboard.arrow.right" -> R.string.action_keyboard_arrow_right
    "keyboard.enter" -> R.string.action_keyboard_enter
    "keyboard.ctrl_enter" -> R.string.action_keyboard_ctrl_enter
    "keyboard.shift_enter" -> R.string.action_keyboard_shift_enter
    "keyboard.backspace" -> R.string.action_keyboard_backspace
    "keyboard.escape" -> R.string.action_keyboard_escape
    "keyboard.tab" -> R.string.action_keyboard_tab
    "keyboard.context_menu" -> R.string.action_keyboard_context_menu
    "window.show_desktop" -> R.string.action_window_show_desktop
    "window.minimize_foreground" -> R.string.action_window_minimize_foreground
    "window.switch_app" -> R.string.action_window_switch_app
    "keyboard.copy" -> R.string.action_keyboard_copy
    "keyboard.paste" -> R.string.action_keyboard_paste
    "media.volume_down" -> R.string.action_media_volume_down
    "media.volume_up" -> R.string.action_media_volume_up
    "media.mute" -> R.string.action_media_mute
    "media.play_pause" -> R.string.action_media_play_pause
    "media.previous" -> R.string.action_media_previous
    "media.next" -> R.string.action_media_next
    "keyboard.page_up" -> R.string.action_keyboard_page_up
    "keyboard.page_down" -> R.string.action_keyboard_page_down
    else -> error("Unknown action ID: $id")
}
