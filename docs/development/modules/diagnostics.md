# Runtime status, diagnostics, and logging

Before diagnosing a fault, confirm the settings process, runtime service, device channels, and functional state, then inspect the relevant logs. Component health reads existing runtime state; see component health observation for detailed boundaries. Before exporting, check the output contents and sharing scope. See the [security policy](../../../SECURITY.md) for security reporting.

- [Runtime status](../../../apps/windows/rc003/src/motedeck/app_runtime_status.py), [diagnostic tracing](../../../apps/windows/rc003/src/motedeck/diagnostic_trace.py), [task-switcher diagnostics](../../../apps/windows/rc003/src/motedeck/task_switcher_diagnostics.py), [voice-host diagnostics](../../../apps/windows/rc003/src/motedeck/voice_host_diagnostics_windows.py), and [log export](../../../apps/windows/rc003/src/motedeck/log_export.py).
- Regression entry points: [component health](../../../apps/windows/rc003/tests/test_component_health.py), [task-switcher diagnostics entry](../../../apps/windows/rc003/tests/test_task_switcher_diagnostics_entry.py), [privacy contract](../../../apps/windows/rc003/tests/test_privacy_contract.py), [diagnostic trace](../../../apps/windows/rc003/tests/test_diagnostic_trace.py), [diagnostic evidence](../../../apps/windows/rc003/tests/test_diagnostic_evidence.py), [log export](../../../apps/windows/rc003/tests/test_log_export.py), [log-bundle scope](../../../apps/windows/rc003/tests/test_log_bundle_scope.py), [unexpected-exit diagnostics](../../../apps/windows/rc003/tests/test_desktop_exit_diagnostics.py), [voice-host diagnostics](../../../apps/windows/rc003/tests/test_voice_host_diagnostics.py), [Windows check-and-repair](../../../apps/windows/rc003/tests/test_windows_diagnostics.py), [shutdown diagnostics](../../../apps/windows/rc003/tests/test_shutdown_diagnostics.py), and owned diagnostic [process](../../../apps/windows/rc003/tests/test_owned_diagnostic_process.py)/[capture](../../../apps/windows/rc003/tests/test_owned_diagnostic_capture.py) tests. The WeType timeline tool is documented below; its tests and a live WeType session remain separate verification.

## Slow WeType opening

Search `app.log` and its numbered backups for `wetype_segment`. Use the process's time range and the same `segment` number to compare `long_press_confirmed`, `wake_worker_started`, `wake_pre_hold_probe`, `wake_hold_preparing`, and `wake_hold_dispatched`. The segment's `t` is monotonic time in seconds. The `*_ms` fields are milliseconds.

- `wake_worker_started` measures the time from scheduling the worker to entry. The gap from worker entry to the first probe can include validation and voice lock contention.
- `wake_pre_hold_probe` records the guard loop's capture check (`phase=guarded_gap`) and the last check before preparing the hotkey (`phase=final_idle_check`). `switch=0` means the first hold. `elapsed_ms` is the whole check. The native probe breaks this down into shared-lock wait (`probe_lock_ms`), helper setup through sending the request (`probe_setup_ms`), and time until a reply or timeout (`probe_reply_ms`). A field appears once that part has been measured. Reply time includes pipe transit and Windows audio-session work.
- `wake_hold_dispatched` separates waiting for the voice lock, initial guard checks, TSF and its rechecks, editor receipt setup and final rechecks, and the dispatch call itself (`elapsed_ms`). For the OS-side key edge, align these events with `voice_native_edge` and `low_level_hook` in the opted-in diagnostic trace. The separate `voice_host_observation.capture_query_duration_ms` measures background sampling.

The timing records contain capture state and durations. They do not contain audio or editor text.

## WeType preview and text after release

In the opted-in `diagnostic-trace.jsonl`, follow `voice_host_observation` for one `attempt_id` and compare its key events with `wetype_segment` in `app.log` using the process and monotonic timestamps. A successful native key release starts four seconds of faster sampling. Compare `target_input.query_started_monotonic_ms` with `native_key_up_monotonic_ms` to place the asynchronous editor query on the timeline. Match `target_ref` before comparing character counts.

`target_input.composition_state` reports whether the editor exposes an active IME composition. It can also be `unsupported` or `query_failed`. The trace records only character counts and composition state. Counts can include provisional text and can miss changes between samples. Visible WeType windows are tracked by a window reference, class, and size. A shared window class can represent several WeType interfaces, so visibility provides timing evidence. [Microsoft UI Automation composition documentation](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationtexteditpattern-getactivecomposition)

While detailed tracing is enabled, ButtonPoint subscribes to Windows UI Automation text-change notifications on the focused, non-password editor for the active voice attempt. `voice_editor_text_changed` records the callback time and editor reference. It can reveal changes between length samples, including same-length replacements when the editor reports them. `voice_editor_event_status` reports subscription availability and rate limiting. The subscription ends when the observation closes or the probe detects focus leaving the editor. Providers can coalesce or omit notifications. The event count alone cannot establish how many final insertions occurred. [Microsoft UI Automation event documentation](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-event-ids)

From the repository root, run the timeline tool after a duplicate or late commit. It reads the current and retained rotations in the local ButtonPoint log directory, and prints key release, short-switch, window, composition, text-change, and clipboard-sequence metadata in time order.

```powershell
py -3.12 apps/windows/rc003/scripts/wetype_commit_timeline.py --minutes 10
py -3.12 apps/windows/rc003/scripts/wetype_commit_timeline.py --since "2026-11-26T16:53:00" --until "2026-11-26T16:56:00"
```

Use `--log-dir` for an extracted bundle, `--pid` to narrow to one process, and `--attempt` to filter the detailed trace to one attempt ID prefix while retaining the application log for context. The tool reads logs and writes its report to standard output. The report excludes dictated text, clipboard contents, and window titles.
