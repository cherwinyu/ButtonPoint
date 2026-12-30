"""RuntimeStatusMixin implementation, split along upstream MoteDeck module boundaries.

Method bodies retain ButtonPoint private behavior; lifecycle ownership stays
with RC003App. This module does not start threads or devices on import.
"""
from __future__ import annotations
import asyncio
import os
import time
from typing import Optional
from . import __version__
from . import bridge_runtime_status, element_navigation_runtime, rc003_connection_events_windows, remote_selection, voice_playback_session_windows
from . import voice_setup_verification
from .bluetooth_connection_diagnostics import BluetoothConnectionObservation
from .app_constants import (
    _RUNTIME_STATUS_HEARTBEAT_SECONDS,
)


class BridgeCleanupPending(RuntimeError):
    """Retain the app owner until its in-flight workers really terminate."""

    def __init__(self, owner):
        super().__init__("bridge shutdown incomplete: cleanup pending")
        self.owner = owner


class RuntimeStatusMixin:

    def _current_voice_runtime_state(self):
        with self._runtime_status_lock:
            return self._runtime_voice_state

    def _on_voice_audio_first_frame(self):
        with self._runtime_status_lock:
            voice_active = self._runtime_voice_active
        if voice_active:
            self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_RECEIVING_AUDIO)

    async def run_forever(self) -> None:
        # 启动时让话筒键警告对齐当前生效的映射：绑着普通动作就直接置上，
        # 不必等第一次按键事件；绑着语音键则保持干净。
        heartbeat = self._event_loop.create_task(
            self._runtime_status_heartbeat()
        )
        connection_events = None
        try:
            self._register_mouse_input_owner()
            self._publish_voice_mic_blocked_from_mapping()
            # Publish the PR 9 tray slot only after input-owner registration.
            self._set_runtime_voice_active_slot(self._active_voice_slot())
            if self._chromecast_real:
                self._chromecast_runtime = self._create_chromecast_runtime()
                # 软件方案（按前台应用/切换快捷键覆盖映射）在谷歌遥控器链路
                # 同样要生效；chromecast_runtime 自己不管 preset，循环必须在
                # 这里启动，否则切到该机型后永远只用全局映射。
                self._start_preset_switching()
                await self._chromecast_runtime.run()
                return
            self._start_input_channels()
            self._start_preset_switching()
            event_driven = (
                os.name == "nt"
                and getattr(self, "_remote_profile", "") == remote_selection.RC003_PROFILE
            )
            if event_driven:
                connection_events = rc003_connection_events_windows.RC003ConnectionEvents(
                    selected_key=self._selected_remote_key,
                    loop=self._event_loop,
                    on_connected=self._supervisor.notify_device_connected,
                    on_disconnected=self._on_windows_device_disconnected,
                    on_unavailable=self._supervisor.invalidate_device_readiness,
                    logger=self._logger,
                )
                try:
                    connection_events.start()
                except Exception:
                    self._logger.exception(
                        "RC003 Windows connection notifications unavailable; manual reconnect remains available"
                    )
                else:
                    self._logger.info("RC003 Windows connection notifications registered")
                await self._supervisor.run_forever(event_driven=True)
                return
            await self._supervisor.run_forever()
        finally:
            if connection_events is not None:
                connection_events.close()
            try:
                await self._stop_preset_switching()
                if not self._chromecast_real:
                    self._stop_input_channels()
            finally:
                self._mouse_input_release_allowed = True
                self._finish_bridge_cleanup()
                element_navigation_runtime.clear_diagnostic_trace(self._diagnostic_trace)
                if self._voice_gesture_diag.close() is False:
                    self._logger.warning("Voice gesture diagnostics cleanup is still pending")
                self._diagnostic_trace.close()
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)

    async def stop(self) -> bool:
        try:
            guard = getattr(self, "_playback_unmute_guard", None)
            if guard is not None:
                guard.shutdown()
            if self._chromecast_real:
                if self._chromecast_runtime is not None:
                    await self._chromecast_runtime.stop()
            else:
                await self._supervisor.stop()
        finally:
            complete = self._finish_bridge_cleanup()
        return complete

    def _register_mouse_input_owner(self) -> None:
        from . import mouse_control
        self._mouse_input_owner_registration_attempted = True
        try:
            mouse_control.register_input_owner(
                self, self._quiesce_mouse_input_owner, self._resume_mouse_input_owner
            )
        finally:
            # Registration may retain this owner before endpoint startup fails.
            # A different owner's failed-registration rejection is not our lease.
            self._mouse_input_owner_registered = (
                mouse_control.registered_input_owner_is(self)
            )

    def _quiesce_mouse_input_owner(self) -> bool:
        # Mouse service invokes this on its one retained cleanup worker, never
        # while holding its registry lock. The caller bounds its ACK wait.
        with self._input_arbitration_lock:
            buttons = set(getattr(self, "_pointer_owned_gesture_buttons", ()))
            buttons.update(getattr(self, "_pointer_consumes_single", ()))
            if buttons:
                held = buttons.intersection(self._pointer_consumes_single)
                self._block_input_until_release(held)
                self._button_gestures.cancel_buttons(buttons)
                self._pointer_consumes_single.difference_update(buttons)
                getattr(self, "_pointer_owned_gesture_buttons", set()).difference_update(buttons)
            with self._button_action_lock:
                # cancel_buttons releases only the matching gesture tokens.
                # Do not inject global key-up or release unrelated active holds.
                leases_clear = not (
                    self._button_hold_release_pending
                    or self._button_key_release_pending
                    or self._button_mouse_release_pending
                )
        pointer_clear = self._remote_pointer.quiesce(timeout=0.2)
        return bool(leases_clear and pointer_clear)

    def _resume_mouse_input_owner(self) -> bool:
        return bool(self._remote_pointer.resume())

    def _finish_mouse_input_shutdown(self, timeout: float) -> bool:
        if not getattr(self, "_mouse_input_owner_registered", False):
            return True
        if not getattr(self, "_mouse_input_release_allowed", False):
            return False
        from . import mouse_control
        if not mouse_control.release_registered_input_owner(self, timeout=timeout):
            return False
        if not mouse_control.unregister_input_owner(self):
            return False
        self._mouse_input_owner_registered = False
        return True

    def _finish_bridge_cleanup(
        self, timeout: float = 0.2, *, log_pending: bool = True
    ) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        try:
            mouse_clear = self._finish_mouse_input_shutdown(
                max(0.0, deadline - time.monotonic())
            )
        except Exception:
            mouse_clear = False
            self._logger.exception("bridge mouse input cleanup failed")
        self._mouse_input_cleanup_pending = not mouse_clear
        if not mouse_clear and log_pending:
            self._logger.error("bridge cleanup_pending: mouse input owner")
        voice_ui_clear = self._finish_voice_ui_shutdown(
            max(0.0, deadline - time.monotonic()), log_pending=log_pending
        )
        return mouse_clear and voice_ui_clear

    def _finish_voice_ui_shutdown(
        self, timeout: float = 0.2, *, log_pending: bool = True
    ) -> bool:
        # Both owners must be attempted even when one raises or times out.
        # The existing bridge cleanup-pending loop retains the app/mutex and
        # retries these receipts; a bounded UI wait is never a false ACK.
        deadline = time.monotonic() + max(0.0, timeout)
        pending = []
        for name in ("_voice_mode_toast_watch", "_voice_mode_toast",
                     "_voice_network_toast", "_voice_network_monitor"):
            owner = getattr(self, name, None)
            if owner is None:
                continue
            try:
                if owner.stop(timeout=max(0.0, deadline - time.monotonic())) is not True:
                    pending.append(name)
            except Exception:
                pending.append(name)
                self._logger.exception("voice UI shutdown failed: %s", name)
        self._voice_ui_cleanup_pending = tuple(pending)
        if pending and log_pending:
            self._logger.error("bridge cleanup_pending: %s", ", ".join(pending))
        return not pending

    def request_connection_retry_now(self) -> None:
        if self._chromecast_real:
            # The Chromecast receiver owns its own retry/stop cycle.
            return
        self._logger.info("manual reconnect requested; waking connection supervisor")
        self._supervisor.request_retry_now()

    def _wake_rc001_retry_from_input(self) -> None:
        if (
            os.name == "nt"
            and self._remote_profile == remote_selection.RC001_PROFILE
            and self._accept_input_events
        ):
            self._supervisor.wake_retry_backoff_from_input()

    async def _runtime_status_heartbeat(self) -> None:
        from .voice_recovery_files import expire_recordings
        first_recording = self._config_root / "WeTypeRecovery" / "pending.wav"
        next_expiry_check = 0.0
        while True:
            self._publish_runtime_status()
            self._observe_component_health(trigger="heartbeat")
            retention = self._voice_cache_retention_minutes
            if retention is not None and time.monotonic() >= next_expiry_check:
                next_expiry_check = time.monotonic() + 60
                try:
                    if first_recording.parent.is_dir():
                        await asyncio.to_thread(expire_recordings, first_recording, retention, self._logger)
                except OSError as exc:
                    self._logger.warning("voice_cache expiry_deferred error=%s", exc)
            await asyncio.sleep(_RUNTIME_STATUS_HEARTBEAT_SECONDS)

    def _publish_runtime_status(
        self,
        state: Optional[bridge_runtime_status.BridgeConnectionState] = None,
    ) -> None:
        with self._runtime_status_lock:
            if state is not None and state is not bridge_runtime_status.BridgeConnectionState.CONNECTING:
                observation = getattr(getattr(self, "_ble_session", None), "connection_observation", None)
                if isinstance(observation, BluetoothConnectionObservation):
                    previous = getattr(self, "_runtime_bluetooth_connection", None)
                    self._runtime_bluetooth_connection = observation
                    if observation != previous:
                        self._logger.info("Bluetooth connection observed: %s", observation.encode())
                        trace = getattr(self, "_diagnostic_trace", None)
                        if trace is not None:
                            try:
                                trace.record_bluetooth_connection(observation)
                            except Exception:
                                pass
            if state is not None:
                self._runtime_connection_state = state
            if (
                self._runtime_connection_state
                is not bridge_runtime_status.BridgeConnectionState.CONNECTED
            ):
                self._runtime_battery_level = None
                self._runtime_remote_model = ""
            try:
                bridge_runtime_status.publish_status(
                    self._config_root,
                    self._runtime_connection_state,
                    identity=self._runtime_identity,
                    raw_input_state=self._runtime_raw_input_state,
                    hid_tap_state=self._runtime_hid_tap_state,
                    voice_key_physicalizer_state=(
                        self._runtime_voice_key_physicalizer_state
                    ),
                    last_button_at=self._runtime_last_button_at,
                    last_button_source=self._runtime_last_button_source,
                    voice_active=self._runtime_voice_active,
                    voice_active_slot=self._runtime_voice_active_slot,
                    voice_runtime_state=self._runtime_voice_state,
                    voice_network_notice=getattr(self, "_runtime_voice_network_notice", ""),
                    voice_runtime_provider=self._runtime_voice_provider,
                    voice_runtime_updated_at=self._runtime_voice_updated_at,
                    voice_mic_blocked_reason=self._runtime_voice_mic_blocked,
                    battery_level=self._runtime_battery_level,
                    remote_model=self._runtime_remote_model,
                    voice_setup_observation=voice_setup_verification.snapshot(self),
                    voice_setup_connection=voice_setup_verification.connection_generation(self),
                    bluetooth_connection=getattr(self, "_runtime_bluetooth_connection", None),
                )
            except (OSError, ValueError):
                self._logger.exception(
                    "bridge runtime status update failed: state=%s",
                    self._runtime_connection_state.value,
                )
        if state is not None:
            trigger = (
                "reconnect"
                if state is bridge_runtime_status.BridgeConnectionState.CONNECTED
                else "connection_state"
            )
            self._observe_component_health(trigger=trigger)

    def _set_runtime_input_state(
        self,
        *,
        raw_input_state: Optional[str] = None,
        hid_tap_state: Optional[str] = None,
        voice_key_physicalizer_state: Optional[str] = None,
    ) -> None:
        with self._runtime_status_lock:
            if raw_input_state is not None:
                self._runtime_raw_input_state = str(raw_input_state)
            if hid_tap_state is not None:
                self._runtime_hid_tap_state = str(hid_tap_state)
            if voice_key_physicalizer_state is not None:
                self._runtime_voice_key_physicalizer_state = str(
                    voice_key_physicalizer_state
                )
        self._publish_runtime_status()

    def _set_runtime_voice_active(self, active: bool) -> None:
        active = bool(active)
        with self._runtime_status_lock:
            if active == self._runtime_voice_active:
                return
            self._runtime_voice_active = active
        self._publish_runtime_status()

    def _set_runtime_voice_network_notice(self, notice: str) -> None:
        with self._runtime_status_lock:
            if notice == getattr(self, "_runtime_voice_network_notice", ""):
                return
            self._runtime_voice_network_notice = notice
        self._publish_runtime_status()

    def _set_runtime_voice_active_slot(self, slot: object) -> None:
        """记录当前生效的语音键槽位，供设置端托盘徽章跟随。"""

        try:
            resolved = int(slot)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            resolved = -1
        with self._runtime_status_lock:
            if resolved == self._runtime_voice_active_slot:
                return
            self._runtime_voice_active_slot = resolved
        self._publish_runtime_status()
        self._warm_wetype_network(resolved)
        # 进程内桥接：槽位一变就直推设置端，托盘徽章切换不再等轮询。
        bridge_runtime_status.notify_voice_active_slot_changed(resolved)

    def _set_runtime_battery_level(self, level: Optional[int]) -> None:
        resolved = None if level is None else int(level)
        if resolved is not None and not 0 <= resolved <= 100:
            return
        with self._runtime_status_lock:
            if (
                self._runtime_connection_state
                is not bridge_runtime_status.BridgeConnectionState.CONNECTED
            ):
                return
            if resolved == self._runtime_battery_level:
                return
            self._runtime_battery_level = resolved
        self._publish_runtime_status()

    def _set_runtime_voice_result(
        self,
        state: str,
        *,
        provider: Optional[str] = None,
    ) -> None:
        # RC003 no longer selects an input method: the recorded shortcut is the
        # only thing replayed, so there is no provider identity to publish.
        resolved_provider = str(provider) if provider else ""
        with self._runtime_status_lock:
            previous_state = getattr(self, '_runtime_voice_state', 'not_tested')
            previous_provider = getattr(self, '_runtime_voice_provider', '')
            self._runtime_voice_state = str(state)
            self._runtime_voice_provider = str(resolved_provider)
            self._runtime_voice_updated_at = time.time()
        self._publish_runtime_status()
        self._observe_component_health(trigger="voice_session")
        trace = getattr(self, '_diagnostic_trace', None)
        if ((previous_state, previous_provider) != (str(state), str(resolved_provider))
                and state in {bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED,
                              bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED,
                              bridge_runtime_status.VOICE_RUNTIME_OUTPUT_OPEN_FAILED}):
            self._logger.warning("Voice runtime failed: state=%s provider=%s", state, resolved_provider,
                                 extra={"failure_key": f"voice:{resolved_provider}:{state}"})
        if (state == bridge_runtime_status.VOICE_RUNTIME_HOST_UNCONFIRMED
                and (previous_state, previous_provider) != (str(state), str(resolved_provider))):
            self._logger.info("Voice runtime unconfirmed: state=%s provider=%s; audio received, host capture unknown",
                              state, resolved_provider)
        if trace is not None and (previous_state, previous_provider) != (str(state), str(resolved_provider)):
            try:
                trace.emit('voice_runtime_state', state=str(state), previous_state=previous_state,
                           provider=str(resolved_provider),
                           confirmation_scope='transport_only', recognition_success='unknown',
                           **trace.current_context())
            except Exception:
                pass  # Diagnostic failures must never change voice state or cleanup.

    def _prepare_wetype_playback_mute_guard(self):
        sink = self._voice_audio.sink
        if sink is None or not getattr(sink, "ready", False):
            return None
        name = getattr(sink, "endpoint_name", "")
        if not isinstance(name, str) or not name:
            return None
        return voice_playback_session_windows.prepare_playback_mute_guard(name)

    def _record_runtime_button(self, event_source: str) -> None:
        now_wall = time.time()
        now_monotonic = time.monotonic()
        with self._runtime_status_lock:
            self._runtime_last_button_at = now_wall
            self._runtime_last_button_source = str(event_source)
            if now_monotonic - self._runtime_last_button_publish_monotonic < 0.5:
                return
            self._runtime_last_button_publish_monotonic = now_monotonic
        self._publish_runtime_status()

    def clear_runtime_status(self) -> None:
        try:
            bridge_runtime_status.clear_status(
                self._config_root,
                pid=os.getpid(),
            )
        except OSError:
            self._logger.exception("bridge runtime status cleanup failed")

    def _record_device_diagnostic_context(self) -> None:
        selected = remote_selection.normalize(self._config.get(remote_selection.KEY))
        self._diagnostic_trace.emit(
            "device_context", app_version=__version__,
            selected_ref=selected["active"][:12],
            registered=[{"device_ref": row["key"][:12], "profile": row["profile"]}
                        for row in selected["devices"]],
        )

    def _set_runtime_voice_mic_blocked(self, reason: str) -> None:
        """Publish why unsolicited physical-mic audio is being dropped.

        An empty reason means the physical mic button is (or resolves to) a
        voice action, so audio flows normally. This mirrors the runtime
        status plumbing so the settings UI can surface the block instead of
        leaving the drop visible only in the log file.
        """
        reason = str(reason)
        with self._runtime_status_lock:
            if reason == self._runtime_voice_mic_blocked:
                return
            self._runtime_voice_mic_blocked = reason
        self._publish_runtime_status()

    def _publish_voice_mic_blocked_from_mapping(self) -> None:
        """让话筒键警告跟随当前生效的映射，而不是只等音频事件置位。

        映射每次变化（保存重载、应用条覆盖/恢复、启动）都会调用这里：
        话筒键此刻解析成语音动作就清掉警告，绑成普通动作就置上——判定
        与 AudioStarted 仲裁点完全一致（_is_voice_primary_button）。
        """

        self._set_runtime_voice_mic_blocked(
            "" if self._is_voice_primary_button("mic") else "mic_ordinary_mapping"
        )


    def _observe_component_health(self, *, trigger: str):
        """Record four-layer health. This does not start recovery."""

        try:
            from . import component_health

            snapshot = self._component_health_snapshot(trigger)
            report = component_health.evaluate(
                snapshot,
                now=time.monotonic(),
                policy=component_health.DEFAULT_POLICY,
            )
            component_health.emit_report(
                report,
                self._logger,
                previous=getattr(self, "_component_health_last_report", None),
            )
            self._component_health_last_report = report
            return report
        except Exception:
            logger = getattr(self, "_logger", None)
            if logger is not None:
                logger.exception("component health observation failed")
            return None

    def _component_health_snapshot(self, trigger: str):
        from . import component_health

        connection = getattr(self, "_runtime_connection_state", None)
        connection_state = getattr(connection, "value", None) or str(connection or "unknown")
        supervisor = getattr(self, "_supervisor", None)
        shutting_down = bool(
            getattr(self, "_mouse_input_release_allowed", False)
            or getattr(supervisor, "_stopping", False)
        )
        mouse_expected = bool(getattr(self, "_mouse_input_owner_registered", False))
        mouse_ticket_active = None
        mouse_engine_active = None
        mousemaster_job_owned = None
        try:
            from . import mouse_control
            from .mouse_input_owner import registry

            mouse_engine_active = bool(mouse_control.is_engine_active())
            ticket = getattr(mouse_control, "_engine_ticket", None)
            if ticket is None:
                ticket = getattr(self, "_input_ticket", None)
            if hasattr(registry, "ticket_is_active"):
                mouse_ticket_active = bool(registry.ticket_is_active(ticket)) if ticket is not None else False
            if mouse_engine_active or mouse_ticket_active or mouse_expected:
                mouse_expected = True
            snapshot_fn = getattr(getattr(mouse_control, "supervisor", None), "snapshot", None)
            if callable(snapshot_fn):
                mouse_snapshot = snapshot_fn()
                owned = getattr(mouse_snapshot, "owned_pids", ()) or ()
                mousemaster_job_owned = bool(owned)
        except Exception:
            pass

        voice = self._component_health_voice_fields()
        return component_health.RuntimeHealthSnapshot(
            trigger=trigger,
            shutting_down=shutting_down,
            app_pid=__import__("os").getpid(),
            app_alive=True,
            app_path=str(getattr(self, "_install_dir", "") or "") or None,
            expected_app_path=str(getattr(self, "_install_dir", "") or "") or None,
            runtime_generation=getattr(self, "_ble_callback_generation", None),
            wrapper_alive=None,
            mousemaster_expected=mouse_expected,
            mousemaster_job_owned=mousemaster_job_owned,
            connection_state=str(connection_state),
            hid_state=str(getattr(self, "_runtime_hid_tap_state", "unknown") or "unknown"),
            raw_input_state=str(getattr(self, "_runtime_raw_input_state", "unknown") or "unknown"),
            mouse_owner_registered=getattr(self, "_mouse_input_owner_registered", None),
            mouse_ticket_active=mouse_ticket_active,
            mouse_engine_active=mouse_engine_active,
            work_loop_alive=(
                None
                if supervisor is None
                else (not bool(getattr(supervisor, "_stopping", False)))
            ),
            **voice,
        )

    def _component_health_voice_fields(self) -> dict:
        fields = {
            "voice_physical_down": None,
            "voice_should_capture": None,
            "voice_frames_received": None,
            "voice_output_pending": None,
            "voice_output_advancing": None,
            "voice_generation": None,
            "callback_generation": None,
            "voice_released": None,
            "voice_legal_tail_complete": None,
            "voice_hotkey_held": None,
            "recognition_observed": "unknown",
            "insertion_observed": "unknown",
        }
        lock_holder = getattr(self, "_voice_shortcut", None)
        lock = getattr(lock_holder, "lock", None)

        def _read():
            physical = None
            reader = getattr(self, "_physical_voice_button_is_down_locked", None)
            if callable(reader):
                physical = bool(reader())
            key_up_debt = getattr(self, "_ime_voice_key_up_after_preroll", None)
            pending_release = getattr(self, "_ime_voice_pending_confirm_release", None)
            preroll = getattr(self, "_ime_voice_preroll_playing", None)
            flush_thread = getattr(self, "_ime_voice_flush_thread", None)
            forwarding = getattr(self, "_voice_pcm_forwarding_enabled", None)
            token = getattr(self, "_ime_voice_delivery_token", None)
            press = getattr(self, "_voice_press_snapshot", None)
            fields["voice_physical_down"] = physical
            fields["voice_generation"] = getattr(press, "owner", None)
            fields["voice_should_capture"] = physical
            if physical is None:
                return
            released = (not physical) and bool(key_up_debt or pending_release)
            flushing = bool(preroll) or flush_thread is not None
            fields["voice_released"] = released
            fields["voice_output_pending"] = bool(flushing or forwarding)
            fields["voice_output_advancing"] = bool(preroll or forwarding or flush_thread)
            fields["voice_legal_tail_complete"] = (not flushing) and (forwarding is False)
            fields["voice_hotkey_held"] = token is not None
            fields["voice_frames_received"] = bool(
                getattr(self, "_ime_voice_capture_samples", 0)
                or getattr(self, "_ime_voice_preroll_submitted_samples", 0)
            )

        # Observation must never wait for the voice owner. Callers can already
        # hold this non-reentrant lock; heartbeat must not block on it either.
        acquired = False
        try:
            if lock is not None:
                acquired = lock.acquire(blocking=False)
                if not acquired:
                    return fields
            _read()
        except Exception:
            return fields
        finally:
            if acquired:
                lock.release()
        return fields
