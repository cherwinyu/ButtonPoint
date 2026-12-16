"""In-process desktop entry for Bluetooth-phone consent, independent of RC003."""
from __future__ import annotations

import time

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QProxyStyle, QStyle, QVBoxLayout, QHBoxLayout, QWidget,
)

from .backend import interactive_desktop_available
from .host import PhoneHost
from ...ui_translation import translate_user_text as _tr

_PHASES = {
    "off": "手机蓝牙接收已关闭。",
    "starting": "正在注册蓝牙服务，尚不可用。",
    "listening": "蓝牙服务已就绪。只有本机已授权的设备能发送操作。",
    "stopping": "已阻止新操作，正在关闭会话并释放输入。",
    "blocked": "未能确认会话关闭或按键释放。请重试停止，不会创建第二个接收器。",
    "error": "操作未完成。未开放手机输入。",
    "unavailable": "手机控制配置无法安全读取。未开放手机输入。",
}
_PROBLEMS = {
    "config": "请检查 ButtonPoint 私有手机配置。",
    "start": "蓝牙监听或系统 SDP 注册失败。",
    "receiver_busy": "手机接收服务已被占用或无法取得所有权。关闭原接收器后重试。",
    "listen_lost": "蓝牙服务已停止响应，需先关闭现有监听再重新启用。",
    "stop": "请在原会话完成清理后重试停止。",
    "preference": "未能保存启停设置，下次启动仍按已保存的值处理。",
    "worker": "无法启动手机控制管理任务。",
    "session_invalidation": "设备已暂停或撤销，但未确认原会话关闭。请停止接收重试。",
}
_DEVICE_STATES = {"pending": "待本机授权", "approved": "允许", "paused": "已暂停", "revoked": "已撤销"}
_VOICE_ACTIVITY = {
    "preparing": "正在准备本次听写。",
    "recording": "已允许手机采集，等待音频上传。",
    "processing": "正在处理本次上传音频，文字以目标输入框为准。",
    "cancelling": "正在取消并释放本次听写。",
}


def _surface_headline(surface) -> str:
    if surface is None:
        return ""
    return surface.headline_zh if _tr("控制设备列表") == "控制设备列表" else surface.headline_en


def _paint_skin(painter, controller, slot, box, dark, opacity):
    image = controller.qt_image(slot, dark)
    if image is None or image.isNull():
        return
    asset = controller.asset(slot, dark, controller.generation)
    target = QRectF(box)
    painter.save()
    try:
        painter.setOpacity(painter.opacity() * opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if asset.get("mode") != "nine":
            painter.drawImage(target, image)
            return
        left, top, right, bottom = asset["insets"]
        if target.width() < left + right or target.height() < top + bottom:
            return
        sl, st, sr, sb = asset["slice"]
        source_x = (0, sl, image.width() - sr, image.width())
        source_y = (0, st, image.height() - sb, image.height())
        target_x = (target.left(), target.left() + left, target.right() - right, target.right())
        target_y = (target.top(), target.top() + top, target.bottom() - bottom, target.bottom())
        for row in range(3):
            for col in range(3):
                source = QRectF(
                    source_x[col], source_y[row],
                    source_x[col + 1] - source_x[col], source_y[row + 1] - source_y[row],
                )
                destination = QRectF(
                    target_x[col], target_y[row],
                    target_x[col + 1] - target_x[col], target_y[row + 1] - target_y[row],
                )
                if source.isValid() and destination.isValid():
                    painter.drawImage(destination, image, source)
    finally:
        painter.restore()


class _PhoneSkinStyle(QProxyStyle):
    def __init__(self, window, base_style):
        super().__init__(base_style)
        self.setParent(window)
        self._window = window

    def drawPrimitive(self, element, option, painter, widget=None):
        super().drawPrimitive(element, option, painter, widget)
        state = option.state
        enabled = bool(state & QStyle.StateFlag.State_Enabled)
        pressed = bool(state & QStyle.StateFlag.State_Sunken)
        selected = bool(state & QStyle.StateFlag.State_Selected)
        hovered = bool(state & QStyle.StateFlag.State_MouseOver)
        on = bool(state & QStyle.StateFlag.State_On)
        primitive = QStyle.PrimitiveElement
        slot = ""
        opacity = .22
        if element == primitive.PE_PanelButtonCommand:
            family = "primary" if widget is self._window.approve else "button"
            suffix = "disabled" if not enabled else "pressed" if pressed else "hover" if hovered else "normal"
            slot = f"controls/{family}-{suffix}"
        elif element == primitive.PE_PanelItemViewItem:
            suffix = "disabled" if not enabled else "selected" if selected else "hover" if hovered else "normal"
            slot = f"controls/list-{suffix}"
        elif element == primitive.PE_PanelLineEdit:
            slot = "controls/field"
        elif element in (primitive.PE_IndicatorCheckBox, primitive.PE_IndicatorRadioButton):
            family = "checkbox" if element == primitive.PE_IndicatorCheckBox else "radio"
            suffix = "disabled" if not enabled else "on" if on else "off"
            slot = f"controls/{family}-{suffix}"
            # Keep the native checked mark visible against arbitrary imagery.
            opacity = .20
        if slot:
            self._window.paint_skin(painter, slot, option.rect, opacity)


class _PhoneDeviceList(QListWidget):
    def __init__(self, window):
        super().__init__()
        self._window = window

    def paintEvent(self, event):
        if self._window.skin_controller is not None:
            with QPainter(self.viewport()) as painter:
                self._window.paint_skin(painter, "surfaces/phone-list", self.viewport().rect(), .24)
        super().paintEvent(event)


class PhoneWindow(QWidget):
    def __init__(self, host: PhoneHost, skin_controller=None, appearance=None):
        super().__init__()
        self.host = host
        self.skin_controller = skin_controller
        self._appearance = appearance
        self._skin_dark = False
        self._skin_style = None
        self._last_skin = None
        self._base_palette = self.palette()
        self._previous = []
        self.setWindowTitle(_tr("ButtonPoint 手机蓝牙控制"))
        self.resize(560, 430)
        layout = QVBoxLayout(self)
        self.enable = QCheckBox(_tr("启用手机蓝牙接收"))
        self.enable.clicked.connect(self._enable)
        layout.addWidget(self.enable)
        self.stop = QPushButton(_tr("急停手机控制"))
        self.stop.clicked.connect(self._stop)
        layout.addWidget(self.stop)
        self.control_admission = QPushButton(_tr("暂停接收新控制"))
        self.control_admission.setEnabled(False)
        self.control_admission.clicked.connect(self._toggle_control_admission)
        layout.addWidget(self.control_admission)
        self.end_control = QPushButton(_tr("结束当前手机控制"))
        self.end_control.setEnabled(False)
        self.end_control.clicked.connect(self._end_control)
        layout.addWidget(self.end_control)
        self.status = self._label()
        self.voice = self._label()
        self.invitation = self._label()
        self.profile = self._label()
        self.feedback = self._label()
        self.handoff = self._label()
        self.handoff.setAccessibleName("Control handoff")
        self.accept_switch = QPushButton(_tr("同意并切换"))
        self.keep_control = QPushButton(_tr("保持原控制"))
        self.accept_switch.clicked.connect(lambda: self._decide("accept"))
        self.keep_control.clicked.connect(lambda: self._decide("reject"))
        self.cancel_switch = QPushButton(_tr("取消切换申请"))
        self.cancel_switch.clicked.connect(self._cancel_outbound)
        self.cancel_switch.setVisible(False)
        coexistence = self._label()
        coexistence.setText(_tr("拖动锁暂不可用：尚未验证实体遥控器与手机共享单一按键持有者。"))
        for label in (self.status, self.voice, coexistence, self.invitation):
            layout.addWidget(label)
        self.invite = QPushButton(_tr("邀请已进行系统蓝牙配对的手机（60 秒）"))
        self.invite.clicked.connect(self._invite)
        layout.addWidget(self.invite)
        self.devices = _PhoneDeviceList(self)
        self.devices.setAccessibleName(_tr("已观察和已授权的手机"))
        self.devices.currentItemChanged.connect(self._select)
        layout.addWidget(self.devices)
        self.request_selected = QPushButton(_tr("申请由所选手机控制"))
        self.request_selected.clicked.connect(self._request_selected)
        self.request_selected.setEnabled(False)
        layout.addWidget(self.request_selected)
        layout.addWidget(self.profile)
        buttons = QHBoxLayout()
        self.approve, self.pause, self.resume, self.revoke, self.retry = (
            QPushButton(_tr(title)) for title in ("授权所选", "暂停", "恢复", "撤销", "重试停止"))
        for key, button in (("approve", self.approve), ("pause", self.pause),
                            ("resume", self.resume), ("revoke", self.revoke)):
            button.clicked.connect(lambda _=False, action=key: self._permission(action))
            buttons.addWidget(button)
        self.retry.clicked.connect(lambda: self._enable(False))
        buttons.addWidget(self.retry)
        layout.addLayout(buttons)
        layout.addWidget(self.handoff)
        decision = QHBoxLayout()
        decision.addWidget(self.accept_switch)
        decision.addWidget(self.keep_control)
        decision.addWidget(self.cancel_switch)
        layout.addLayout(decision)
        layout.addWidget(self.feedback)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)

        if self.skin_controller is not None:
            self.skin_controller.changed.connect(self._refresh_skin)
            if self._appearance is not None:
                self._appearance.darkModeChanged.connect(self._refresh_skin)
            color_scheme_changed = getattr(QApplication.styleHints(), "colorSchemeChanged", None)
            if color_scheme_changed is not None:
                color_scheme_changed.connect(self._refresh_skin)
            self._refresh_skin()

    def _refresh_skin(self, *_):
        controller = self.skin_controller
        theme = controller.theme
        system_is_dark = QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128
        self._skin_dark = (
            bool(self._appearance.property("darkMode")) if self._appearance is not None
            else theme == "dark" or (theme != "light" and system_is_dark)
        )
        dark = self._skin_dark
        skin_key = (controller.generation, theme, dark)
        if self._last_skin == skin_key:
            return
        self._last_skin = skin_key
        if hasattr(controller, "qt_image") and self._skin_style is None:
            self._skin_style = _PhoneSkinStyle(self, self.style().name())
            self.setStyle(self._skin_style)
            for widget in self.findChildren(QWidget):
                widget.setStyle(self._skin_style)
        palette = QPalette(self._base_palette)
        roles = QPalette.ColorRole
        by_role = (
            (roles.Window, "background", "#121212", "#f3f2ee"),
            (roles.WindowText, "textPrimary", "#f4f4f2", "#121212"),
            (roles.Base, "surface", "#1c1c1c", "#ffffff"),
            (roles.AlternateBase, "surfaceMuted", "#2a2a2a", "#e6e4de"),
            (roles.Text, "textPrimary", "#f4f4f2", "#121212"),
            (roles.PlaceholderText, "textSecondary", "#c8c8c4", "#5a5a5a"),
            (roles.Button, "surface", "#1c1c1c", "#ffffff"),
            (roles.ButtonText, "textPrimary", "#f4f4f2", "#121212"),
            (roles.Highlight, "selected", "#383838", "#ecebe7"),
            (roles.HighlightedText, "textPrimary", "#f4f4f2", "#121212"),
            (roles.Mid, "line", "#555555", "#d6d4ce"),
        )
        for role, name, dark_color, light_color in by_role:
            value = controller.color(name, dark, controller.generation)
            if not value and theme:
                value = dark_color if dark else light_color
            if value:
                palette.setColor(role, QColor(value))
        self.setPalette(palette)
        self.update()
        self.devices.viewport().update()
        for button in self.findChildren(QPushButton):
            button.update()

    def paint_skin(self, painter, slot, box, opacity):
        if self.skin_controller is not None and hasattr(self.skin_controller, "qt_image"):
            _paint_skin(painter, self.skin_controller, slot, box, self._skin_dark, opacity)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.skin_controller is not None:
            with QPainter(self) as painter:
                self.paint_skin(painter, "surfaces/phone-panel", self.rect(), .19)
                if (hasattr(self.skin_controller, "qt_image")
                        and self.skin_controller.qt_image("surfaces/phone-panel", self._skin_dark) is not None):
                    fill = self.palette().color(QPalette.ColorRole.Window)
                    for label in (*self.findChildren(QLabel), self.enable):
                        if label.parent() is self and label.isVisible():
                            painter.fillRect(label.geometry(), fill)

    @staticmethod
    def _label():
        label = QLabel()
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def showEvent(self, event):
        self.refresh()
        self._timer.start()
        super().showEvent(event)

    def closeEvent(self, event):
        self._timer.stop()
        self._drop_confirm_receipt()
        self.host.cancel_invite()
        super().closeEvent(event)

    def hideEvent(self, event):
        self._drop_confirm_receipt()
        super().hideEvent(event)

    def _drop_confirm_receipt(self) -> None:
        note = getattr(self.host, "note_control_shown", None)
        if callable(note):
            note(False, getattr(self, "_shown_request", None), getattr(self, "_shown_generation", None))
        self._shown_request = None
        self._shown_generation = None

    def _enable(self, choice):
        self.feedback.clear()
        if not self.host.set_enabled(choice):
            self.feedback.setText(_tr("此时不能更改手机接收状态。"))
        self.refresh()

    def _stop(self):
        self.feedback.clear()
        if not self.host.emergency_stop():
            self.feedback.setText(_tr("急停请求尚未受理，请重试。"))
        self.refresh()

    def _end_control(self) -> None:
        self.feedback.clear()
        if not self.host.end_current_control():
            self.feedback.setText(_tr("此时无法结束当前手机控制。"))
        self.refresh()

    def _request_selected(self) -> None:
        row = self._selected()
        if row is None:
            return
        self.feedback.clear()
        if not self.host.request_phone(row["device_id"]):
            self.feedback.setText(_tr("暂时无法向所选手机发起控制申请。"))
        self.refresh()

    def _cancel_outbound(self) -> None:
        surface = self.host.control_surface()
        if surface is not None and surface.phase == "waiting_phone":
            self.host.decide_control("cancel", surface.request_id)
        self.refresh()

    def _toggle_control_admission(self) -> None:
        self.feedback.clear()
        surface = self.host.control_surface()
        try:
            if surface is not None:
                next_admission = "accepting" if surface.admission == "paused" else "paused"
                if self.host.set_control_admission(next_admission):
                    return
            self.feedback.setText(_tr("手机蓝牙服务尚不可用。"))
        except (ValueError, OSError):
            self.feedback.setText(_tr("未能保存手机控制准入设置。"))
        finally:
            self.refresh()

    def _decide(self, decision: str) -> None:
        decide = getattr(self.host, "decide_control", None)
        if callable(decide):
            decide(decision, getattr(self, "_shown_request", None), getattr(self, "_shown_generation", None))
        self.refresh()

    def _invite(self):
        self.feedback.clear()
        if self.host.status().invite is not None:
            self.host.cancel_invite()
        else:
            try:
                self.host.invite()
            except PermissionError:
                self.feedback.setText(_tr("手机蓝牙服务尚不可用。"))
        self.refresh()

    def refresh(self):
        state = self.host.status()
        self.enable.setChecked(state.phase in {"starting", "listening"} or
                               (state.phase == "error" and state.configured))
        self.enable.setEnabled(state.phase not in {"starting", "stopping", "blocked", "unavailable"})
        activity = ""
        if state.phase == "listening":
            activity = " " + (_tr("手机已授权连接。") if state.active else _tr("当前没有活动手机。"))
        self.status.setText(_tr(_PHASES.get(state.phase, _PHASES["error"])) + activity +
                            (" " + _tr(_PROBLEMS[state.problem]) if state.problem in _PROBLEMS else ""))
        self.stop.setEnabled(state.phase in {"starting", "listening", "blocked"})
        can_end = getattr(self.host, "can_end_current_control", None)
        self.end_control.setEnabled(state.phase == "listening" and callable(can_end) and can_end())
        if state.active and state.voice_phase in _VOICE_ACTIVITY:
            self.voice.setText(_tr(_VOICE_ACTIVITY[state.voice_phase]))
        else:
            self.voice.setText(_tr("手机语音使用微信输入法。请选中电脑输入框并保持焦点，松手后等待听写完成。")
                               if state.voice_available else _tr("手机语音尚未就绪。"))
        self.invite.setEnabled(state.phase == "listening")
        self.invite.setText(_tr("取消本次邀请") if state.invite is not None else
                            _tr("邀请已进行系统蓝牙配对的手机（60 秒）"))
        self.invitation.setText(
            _tr("请在手机上发起连接。授权前核对实际蓝牙地址；系统配对本身不会授权。")
            if state.invite is not None else
            _tr("仅在这里授权。关闭此窗口会取消邀请，不会停止已启用的手机接收。"))
        self.retry.setVisible(state.phase == "blocked")
        records = self.host.devices()
        if self._previous != records:
            previous = self._selected()
            previous_id = previous.get("device_id") if previous else None
            self.devices.clear()
            for row in records:
                item = QListWidgetItem(f"{row['name']} · {row['device_id']} · {_tr(_DEVICE_STATES[row['state']])}")
                item.setData(Qt.ItemDataRole.UserRole, row)
                self.devices.addItem(item)
                if row["device_id"] == previous_id:
                    self.devices.setCurrentItem(item)
            self._previous = records
        surface = None
        reader = getattr(self.host, "control_surface", None)
        if callable(reader):
            surface = reader()
        self.handoff.setText(_surface_headline(surface))
        self.control_admission.setEnabled(surface is not None and state.phase == "listening")
        paused = surface is not None and surface.admission == "paused"
        self.control_admission.setText(_tr("恢复接收新控制") if paused else _tr("暂停接收新控制"))
        waiting = surface is not None and surface.phase == "awaiting_confirm"
        self.accept_switch.setEnabled(waiting)
        self.keep_control.setEnabled(waiting)
        self.cancel_switch.setVisible(surface is not None and surface.phase == "waiting_phone")
        if waiting:
            self._shown_request = surface.request_id
            self._shown_generation = surface.display_generation
            note = getattr(self.host, "note_control_shown", None)
            handle = self.windowHandle()
            shown = (self.isVisible() and not self.isMinimized() and handle is not None
                     and handle.isExposed() and interactive_desktop_available())
            if callable(note):
                note(shown, surface.request_id, surface.display_generation)
            if not shown:
                self._shown_request = None
        else:
            self._shown_request = None
            self._shown_generation = None
        self._select()

    def _selected(self):
        item = self.devices.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _select(self, *_):
        row = self._selected()
        state = row["state"] if row else None
        available = self.host.status().phase not in {"starting", "stopping", "unavailable"}
        self.approve.setEnabled(available and bool(row and row["invite"] is not None))
        self.pause.setEnabled(available and state == "approved")
        self.resume.setEnabled(available and state == "paused")
        self.revoke.setEnabled(available and state in {"approved", "paused"})
        can_request = getattr(self.host, "can_request_phone", None)
        self.request_selected.setEnabled(bool(
            state == "approved" and callable(can_request) and can_request(row["device_id"])
        ))
        self.profile.setText(_tr("设备配置：修订 {}，已保存 {} 项绑定。").format(row['revision'], len(row['bindings']))
                             if row is not None else _tr("设备配置：请选中设备。"))

    def _confirm(self, title, message):
        dialog = QMessageBox(self)
        if self._skin_style is not None:
            dialog.setStyle(self._skin_style)
        dialog.setPalette(self.palette())
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(message)
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        dialog.setStandardButtons(yes | no)
        dialog.setDefaultButton(no)
        dialog.setEscapeButton(no)
        return dialog.exec() == yes

    def _permission(self, action):
        row = self._selected()
        if row is None:
            return
        device_id = row["device_id"]
        self.feedback.clear()
        try:
            if action == "approve":
                if not self._confirm(_tr("核对并授权手机"),
                                     _tr("只授权蓝牙地址 {} 的手机。\n请独立核对地址。允许后，此设备可发送按键和鼠标操作。").format(device_id)):
                    return
                self.host.approve(device_id, row["invite"])
            else:
                if action == "revoke" and not self._confirm(
                    _tr("撤销手机授权"), _tr("撤销 {}，此后需重新邀请才能使用。").format(device_id)):
                    return
                if not self.host.permission(device_id, action):
                    self.feedback.setText(_tr("未能确认原会话已关闭，请重试停止接收。"))
        except (PermissionError, OSError, ValueError, RuntimeError):
            self.feedback.setText(_tr("未完成此操作。请刷新设备并核对本次邀请或授权状态。"))
        finally:
            self.refresh()


class _PhysicalPhonePicker(QWidget):
    """A passive view of the same receive list and transaction as PhoneWindow."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self._service = None
        self._view = None
        self._rendered = None
        self._confirmation = None
        self._dismissed_confirmation = None
        self._result_request = None
        self._result_until = 0.0
        self._result_phase = ""
        self.setWindowTitle(_tr("控制设备列表"))
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint |
                            Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(400, 235)
        layout = QVBoxLayout(self)
        self.active = QLabel()
        self.active.setWordWrap(True)
        layout.addWidget(self.active)
        self.devices = QListWidget()
        self.devices.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.devices.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.devices)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)

    def closeEvent(self, event):
        self._dismissed_confirmation = self._confirmation
        self.stop()
        super().closeEvent(event)

    def _drop_confirmation(self):
        if self._service is not None and self._confirmation is not None:
            self._service.note_shown(False, *self._confirmation)
        self._confirmation = None

    def stop(self):
        self._drop_confirmation()
        if self._service is not None and self._view is not None:
            self._service.note_physical_picker_shown(self._view.token, self._view.revision, False)
        self._view = self._rendered = None
        self._result_request = None
        self._result_until = 0.0
        self.hide()

    def _exposed(self):
        handle = self.windowHandle()
        return self.isVisible() and handle is not None and handle.isExposed() and not self.isMinimized()

    def refresh(self):
        service = self.host.physical_picker_service()
        if service is not self._service:
            self.stop()
            self._dismissed_confirmation = None
            self._service = service
        if service is None:
            return
        view = service.physical_picker_view()
        confirmation = service.physical_confirmation_view()
        if confirmation is not None:
            state = confirmation[0]
            if self._dismissed_confirmation == (state.request_id, state.display_generation):
                confirmation = None
        if view is None and confirmation is None and self._view is None and not self._result_until:
            if self._confirmation is not None:
                self.stop()
            return
        desktop = interactive_desktop_available()
        if not desktop:
            if self._view is not None:
                service.take_physical_picker_phone(self._view.token, False)
            self.stop()
            return
        surface = self.host.control_surface()
        now = time.monotonic()
        if view is not None:
            self._drop_confirmation()
            self._view = view
            self._result_request = None
            self._result_until = 0.0
            records = {row["device_id"]: row["name"] for row in self.host.devices() if row["state"] == "approved"}
            view = service.set_physical_picker_rows(view.token, tuple(records))
            if view is None:
                self.stop()
                return
            display = (view, tuple(records.get(phone, "") for phone in view.phones))
            if display == self._rendered and self._exposed():
                service.note_physical_picker_shown(view.token, view.revision, True)
            else:
                self.devices.clear()
                for phone in view.phones:
                    name = records[phone]
                    if list(records.values()).count(name) > 1:
                        name = f"{name} · {view.phones.index(phone) + 1}"
                    self.devices.addItem(name)
                if view.selected in view.phones:
                    self.devices.setCurrentRow(view.phones.index(view.selected))
                self._rendered = display
            self._view = view
            self.active.setText(_surface_headline(surface))
            self.feedback.setText(_tr("上 / 下选择，OK 申请，Back 退出")
                                  if view.phones else _tr("暂无可申请控制的手机，按 Back 退出。"))
            self.devices.setVisible(True)
            if not self.isVisible():
                self.show()
            return
        if self._view is not None:
            phone = service.take_physical_picker_phone(self._view.token, self._exposed())
            self._view = self._rendered = None
            if not phone:
                self.stop()
                return
            self._result_phase = ""
            self._result_until = now + 3
            if self.host.request_phone(phone):
                surface = self.host.control_surface()
                self._result_request = surface.request_id if surface else None
                self._result_until = now + 25
            else:
                self._result_request = None
                self.feedback.setText(_tr("暂时无法向所选手机发起控制申请。"))
            self.devices.hide()
        if confirmation is not None:
            surface, mode, unavailable, seconds = confirmation
            receipt = (surface.request_id, surface.display_generation)
            if self._confirmation == receipt and self._exposed():
                service.note_shown(not unavailable, *receipt)
            else:
                self._drop_confirmation()
            self._confirmation = receipt
            self.active.setText(_surface_headline(surface))
            instructions = _tr("遥控器确认暂不可用。") if unavailable else _tr(
                "OK 同意，Back 拒绝" if mode == "single" else "双击 OK 同意，Back 拒绝"
            )
            self.feedback.setText(f"{instructions} · " + _tr("剩余 {} 秒").format(seconds))
            self.devices.hide()
            if not self.isVisible():
                self.show()
            return
        self._drop_confirmation()
        if self._result_request and surface is not None and surface.request_id == self._result_request:
            if surface.phase in {"committed", "rejected", "cancelled", "expired", "failed", "superseded"}:
                if self._result_phase != surface.phase:
                    self._result_until = now + 3
            self._result_phase = surface.phase
            self.feedback.setText(_surface_headline(surface))
        elif self._result_request:
            self.stop()
            return
        if now >= self._result_until:
            self.stop()


class PhoneDesktop:
    """One HWND-free host owner; panel destruction never restarts the server."""
    def __init__(self, private_root, skin_controller=None, appearance=None):
        from motedeck.logging_setup import get_logger

        get_logger(private_root)
        self._skin_controller = skin_controller
        self._appearance = appearance
        self._host = PhoneHost(private_root)
        self._panel = None
        self._closing = False
        self._physical_picker = _PhysicalPhonePicker(self._host)
        self._physical_timer = QTimer(self._physical_picker)
        self._physical_timer.setInterval(100)
        self._physical_timer.timeout.connect(self._physical_picker.refresh)
        self._physical_timer.start()

    def start_configured(self):
        if not self._closing:
            self._host.start_configured()

    def open(self):
        if self._closing:
            return
        if self._panel is None:
            self._panel = PhoneWindow(self._host, self._skin_controller, self._appearance)
        self._panel.show()
        self._panel.raise_()
        self._panel.activateWindow()

    def shutdown(self):
        self._closing = True
        self._physical_timer.stop()
        self._physical_picker.stop()
        if self._panel is not None:
            self._panel.close()
        return self._host.shutdown()
