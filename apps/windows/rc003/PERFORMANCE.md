# RC003 Windows performance notes

Status: settings-window, application-action, and audio-control isolation are complete; the real RC003 audio chain is pending retest

First audit: 2026-08-29

Audit source baseline: `b7e0c21a227ad0de9f1c814c312f7f61b0967df1`

## 1. Document responsibilities

This page is the authoritative performance entry for the Windows RC003 main program, and is maintained long-term for:

- Performance baselines for the settings window, the background bridge, BLE/ATVV, buttons, audio, and application actions;
- Reproduced performance issues, performance risks with a clear trigger path, and handling priority;
- Optimization plans, verification metrics, rollback boundaries, and over-optimization that is not recommended;
- Reusable experience from comparable Python, PySide6/QML, WinRT BLE, and PortAudio implementations.

This page does not replace the architectural boundaries in `WINDOWS-ARCHITECTURE-LEDGER.md`, does not record a per-fix running log,
and does not mean a candidate build or a release has been entered. Implementation results and hardware acceptance are still written separately in
`MAINTENANCE.md`, `TESTING.md`, or the corresponding defect record.

`scripts/element_navigation_prototype.py` remains the single algorithm source for element recognition and spatial navigation.
It is now loaded by the element-navigation runtime object inside the desktop main process, and is no longer started as an independent companion process on the normal product path.
UI Automation scans and UI actions return to the Qt event loop; performance continues to live only in the appendix of this page,
and must not be mixed with BLE, button, or audio conclusions. Measurements below represent only the historical baselines noted in each section,
not a remeasurement of the latest source.

## 2. Conclusions for this round

There is currently no evidence that the program has sustained high CPU, an unbounded queue, an obvious memory leak, or insufficient Python audio-compute
capacity. Confirmed issues are concentrated in "blocking work placed on the wrong thread" and "too much work done too early at startup", not in a need to
change language or rewrite all of the code as native modules.

This round has no P1 performance defect. Four P2 items and two P3 items are retained:

| ID | Level | Conclusion | Status |
| --- | --- | --- | --- |
| PERF-001 | P2 | Blocking PortAudio writes shared one worker with BLE control events | Fixed; a bounded playback worker and a stop barrier are wired in; hardware pending |
| PERF-002 | P2 | The settings controller synchronously enumerated audio endpoints and checked voice programs on the GUI thread | Fixed; queries are unified into a controlled background task |
| PERF-003 | P2 | Voice-hotkey operations waited for a background thread with a nested `QEventLoop` | Fixed; changed to a serial asynchronous state machine |
| PERF-004 | P2 | All system diagnostics ran immediately when the settings window was constructed | Fixed; diagnostics start only after the first frame is committed |
| PERF-005 | P3 | All three QML pages were constructed at once on the first screen | Fixed; hidden pages are constructed on first visit and then kept |
| PERF-006 | P3 | Application actions rescanned install paths and the Start Menu every time | Fixed; added a process-level success cache and a short-lived failure cache |

## 3. Measurement boundaries and current baselines

### 3.1 Measurement environment

- Verification date: 2026-08-29.
- Interpreter: the repository's existing `apps/windows/rc003/.venv`.
- Source entry: `apps/windows/rc003/src`.
- Settings-window object counts and QML load times used `QT_QPA_PLATFORM=offscreen`, with the Basic
  style to isolate real desktop painting differences; system queries still called the real interfaces of the current Windows host.
- Audio write duration and tail notifications came from previously verified real-run `app.log` in the session, not simulated values.
- The current PyInstaller build uses one-dir `COLLECT`; there is no extra cost of extracting a one-file build on every start.
- The tables below are not unified scores across computers. Resample after hardware, the Windows audio stack, installed applications, or Bluetooth state changes.

### 3.2 Settings window and startup (audit baseline)

| Item | Current result | Judgment |
| --- | ---: | --- |
| Import `ovb_rc003.qt_settings_app` | About 207 to 250 ms | Can still be profiled, but is not a single primary cause |
| First load of Qt classes | About 75 to 84 ms | Fixed Qt runtime cost |
| Create `SettingsController` | About 219 to 234 ms | Mainly occupied by the first PortAudio endpoint enumeration |
| Create `DiagnosticsController` | About 1.5 ms | Construction is very light, but it immediately starts a full background diagnostic |
| Load complete `main.qml` | About 133 to 180 ms | All three pages constructed, about 1273 QObjects in total |
| First `processEvents()` | About 5 to 6 ms | Not a problem at present |
| One full system diagnostic | About 649 ms | Runs in the background and does not freeze the GUI, but starts too early |

The first audio-endpoint enumeration is about 239 ms; a hot in-process call is about 0.1 ms. Median Sogou and WeChat voice-program status checks
are about 144 ms and 143 ms respectively. Both kinds of call involve system or cross-process queries and should not sit directly on
the synchronous path of GUI construction and ordinary Qt slots.

### 3.3 Retest after settings-window optimizations

On 2026-08-29, five independent-process retests were run with the same `.venv`, `QT_QPA_PLATFORM=offscreen`, and Basic style:

| Item | Result after optimization | Conclusion |
| --- | ---: | --- |
| Create `SettingsController` | 2.87 to 3.19 ms | The first screen no longer waits for endpoint enumeration or voice-program checks |
| Load the Device-page first screen `main.qml` | 62.71 to 79.59 ms | The Buttons and Voice pages were not constructed early |
| QObjects on the Device-page first screen | 262 | A clear reduction from the original about 1273 |
| QObjects after first visit to the Buttons page | 661 | The page is kept after creation, so state is not lost by switching pages |
| QObjects after first visit to the Voice page | 1280 | All three pages are fully available in the end; the optimization target is the first screen, not reducing total features |

Voice-hotkey read, write, read-back, and failure rollback have been changed to serial asynchronous steps. Closing the window first forbids endpoint,
program-status, and hotkey background results from being posted back, then waits for already-started threads within the same overall time limit. The complete settings and
QML targeted tests passed 216 items. Real input methods, remotes, and the audio chain are still accepted under the project's hardware boundaries.

### 3.4 Bridge, buttons, and audio

| Item | Current result | Judgment |
| --- | ---: | --- |
| ADPCM decode, filter, and gain for 240 samples | Median about 0.246 ms | Not a bottleneck |
| PCM statistics | Median about 0.053 ms | Not a bottleneck |
| 48 kHz resample and stereo conversion | Median about 0.077 ms | Not a bottleneck |
| PortAudio stream open | Real logs about 67 to 99 ms | A one-time cost at session start; acceptable, but should continue to be watched |
| Blocking `stream.write()` | Commonly about 14 to 31 ms, historical max about 57.09 ms | Moved to an independent playback worker; no longer occupies BLE decode and control callbacks |
| PortAudio underflow | Verified logs are 0 | Current audio continuity is good |
| Tail notifications processed before `AUDIO_STOP` | 1 to 21 already observed | Proves the shared worker can back up; this is not a purely theoretical issue |

### 3.5 Lightweight paths

| Item | Current result | Judgment |
| --- | ---: | --- |
| `stat` of two configuration files | Median about 0.123 ms | Keep as is |
| Full read of two configurations | Median about 0.402 ms | Keep as is |
| Bridge mutex probe | Median about 0.0085 ms | Keep as is |
| Missing status-file read | About 0.0168 ms | Keep as is |
| Application-action path resolution | Installed about 20 to 78 ms; not found about 89 to 109 ms | Suitable for a process-level cache |

## 4. Historical audit issues and changes

This section keeps the issues and design reasons from the first audit; it is not the current unrepaired list. Retests in section 3 and implementation results in section 6
take priority. Phrases such as "currently called synchronously" and "every time" all refer to that audit baseline.
Before continuing an optimization, first check the current source, and do not re-implement thread isolation, lazy loading, or caching that is already done.

### PERF-001: Separate sequential BLE handling from blocking audio output

Before the fix, the worker of `ble_transport_winrt.RC003BleSession` was responsible for all of:

1. Merging the global order of the control queue and the audio queue;
2. ATVV decode;
3. Calling application-layer control callbacks;
4. Finally entering a blocking `OutputStream.write()`.

Real logs already showed a single write block as high as about 57 ms and as many as 21 pre-stop tail notifications. The existing
sequence and `_drain_audio_before_stop()` kept the audio tail from being overtaken by `AUDIO_STOP`,
but the cost was that control events also had to wait for the blocking write to return.

Current implementation:

- The BLE worker still owns notification ordering, ATVV decode, and control semantics; `_on_pcm_frame()` only copies PCM and enqueues it quickly;
- `audio_playback_worker.py` uses a 64-frame bounded FIFO, and an independent daemon worker executes blocking `stream.write()` serially;
- `AUDIO_STOP` joins a FIFO barrier under the voice-state lock, and host finish continues only after PCM ahead of the barrier has been processed;
- A full queue, a write failure, or a barrier timeout all close this round of forwarding and request a reconnect; the queue does not grow without bound, and writes to a failed endpoint do not continue;
- Cleanup first waits for the queue, then stops the worker, and finally closes the PortAudio sink; sink ownership is kept while the worker has not stopped.

Automated checks on 2026-08-29 covered blocking writes not stalling PCM enqueue, FIFO barrier order, two rapid consecutive
sessions, a full queue, a write failure, barrier and stop timeouts, tail audio preceding host finish,
and sink ownership while the worker had not stopped. The full unittest run had 1651 items passed and 7 skipped for platform
or safety conditions. A real RC003, VB-CABLE, and host on-screen text remain a checkpoint pending live test.

`AUDIO_STOP` must not simply be raised to the highest priority, and the host shortcut must not be released immediately after merely moving the work to another thread;
either approach would reintroduce the already-fixed tail loss or stop reordering. This item involves real device
timing and the audio contract. Implement it with L3 verification, and cover long press, short speech, two rapid consecutive sessions, disconnect, and the stop boundary.

### PERF-002: Do only the minimum synchronous work the first screen needs to display

`SettingsController.__init__()` currently calls `_refresh_endpoint_options()` and
`_refresh_voice_program_status()` synchronously. The former is about 239 ms the first time, the latter about 143 ms. Some paths such as voice-program
switching and start results still check synchronously again.

Recommendations:

- First read the saved endpoint and build the basic model, so the window can appear quickly;
- After the first frame, enumerate endpoints in a unified background querier, then write the list and selection state back through a Qt signal;
- Route all voice-program status checks through the existing "run in the background, merge duplicate requests, drop stale results" pattern;
- While the same query is running, mark pending only once; do not create a new thread for every page signal;
- Keep the open/start/stop/close precheck before saving an endpoint as a synchronous business contract, but continue to place it in an explicit user-action flow.

### PERF-003: Remove nested `QEventLoop`

Although `_execute_voice_hotkey_call()` moved file and host UI work onto a Python background thread,
the GUI slot entered a nested `QEventLoop` and polled completion with a 10 ms `QTimer`. The window
could still appear responsive, but QML bindings, animations, and other events could continue while the original call had not yet returned, creating a re-entrancy
boundary. Qt's official performance documentation explicitly advises against using a homemade event loop to avoid blocking.

Change it to a genuinely asynchronous task entry:

- The slot only snapshots parameters, sets the busy state, and posts the task, then returns immediately;
- After the task completes, a signal returns to the GUI thread to run the success, failure, or rollback state machine;
- A long-lived worker object/QThread may be used, or a controlled Python worker plus Qt signals may be kept;
- Read, write, and rollback for the same provider must be serial; do not operate host settings concurrently just to become asynchronous;
- When the window closes, keep the existing safety contract of a bounded stop and no callbacks into already-destroyed Qt objects.

### PERF-004: Move the full diagnostic after the first frame

`DiagnosticsController.__init__()` immediately calls `refreshDiagnostics()`. One run includes
Windows version, Raw Input, BLE candidates, VB-CABLE, output endpoints, and manual dictation state. On the current machine
one run is about 649 ms. Although it runs on a background thread, it still starts a BLE subprocess and several system enumerations, and widens
resource activity and cleanup scope just as the settings window opens or is closed immediately.

The Device page does need the check results, so completely removing the automatic check is not recommended. First leave the synchronous construction path of the controller and QML,
then schedule the automatic check. If the goal is to wait strictly until the first frame has been committed, use a first-frame signal or a
short delay; do not treat `QTimer.singleShot(0, ...)` as equivalent to "after the first frame". If this is later changed to an on-demand
check, the interaction language for "not checked, checking, normal, needs attention" must be adjusted at the same time. Keep the existing single
worker merge, cancellation events, hard subprocess timeouts, and bounded cleanup on close.

### PERF-005: Delay construction of hidden QML pages

The `StackLayout` in `main.qml` declares `DevicePage`, `ButtonsPage`, and `VoicePage` directly,
so the Buttons page's multiple Repeaters, Canvas, image hotspots, and the Voice page controls were all
constructed before the Device page's first screen. Off-screen measurement of a complete QML load was about 133 to 180 ms, about 1273 QObjects.

Keep synchronous loading of the Device page, and change the Buttons and Voice pages to a `Loader` that creates them on first visit and keeps them after creation.
Do not unload on every page switch, or edit drafts, focus, and scroll position will be lost. Before implementing, use the QML
Profiler to confirm object-creation and binding cost; after implementing, check objectName automated tests, the hotkey-recording dialog,
Canvas wiring, scroll position, and state refresh on first entry to a page.

### PERF-006: Cache application-action resolution results

`resolve_application_command()` re-ran PATH, common install-directory, WindowsApps,
and Start Menu scans every time. Application actions are not executed in the Raw Input native callback, so this does not currently block
the hook; each trigger still added about 20 to 109 ms extra, though.

Use a process-level cache, and do not write it into user configuration:

- Cache successful results by `ActionKind`, and quickly confirm the target still exists before launch;
- Use a short-lived negative cache for not-found results, so a newly installed application does not stay invalid for a long time;
- On a launch failure, clear that entry and allow the next call to resolve again;
- Do not persist absolute paths; keep the current privacy and cross-install-location boundaries.

## 5. Paths that are not currently a problem

- Configuration hot-reload only does two `stat`s, and reads JSON only after a change; current cost is well under 1 ms.
- Settings-window bridge-state polling and status-file reads are light; the current 1 to 2 second interval does not need to become a complex push.
- The 1.5-second voice-program refresh already runs in the background, with running/pending merge; what needs to be fixed is the remaining
  synchronous entry points, not deleting the background refresh.
- The total of single-frame ADPCM, filter, gain, statistics, and resample is far below one audio frame's duration; there is currently no reason to
  rewrite it in C/C++, Cython, or Rust.
- The native BLE notification callback only does a bounded, non-blocking enqueue; the control queue and the audio queue are already separate. When audio is full,
  the oldest audio is dropped; when the control queue is full, it fails and reconnects. The problem was the downstream worker also carrying blocking playback.
- PCM progress logs are recorded only on frames 1 and 10 and every 200 frames, not written per frame. Do not introduce
  `QueueHandler` for now; change it only if later measurement shows disk logging blocking a hot path.
- PyInstaller is currently one-dir; do not change to one-file just so that "a single file looks tidier". The latter would
  add startup extraction and temporary-directory cost.
- Do not hand-tune every QML binding. First use the QML Profiler to find high-frequency bindings, then handle real hot spots.

## 6. Original implementation order and completion record

### Phase A: First establish repeatable measurement

- Settings-startup records: Python entry, Qt class load, controller construction, QML load, first-frame complete;
- Audio records: BLE enqueue-to-handle latency, PCM queue depth and oldest-block age, playback write/callback state;
- Application-action records: first resolve, cache hit, and the launch-call stages;
- Use `cProfile` for long Python paths, `-X importtime` for cold-start imports, and the QML
  Profiler for QML creation, binding, and painting. The three have different uses and cannot replace one another.

### Phase B: Settings-window responsiveness

Handle PERF-002, PERF-003, and PERF-004 first, then handle PERF-005 according to QML Profiler results.
The completion standard is: the first screen does not wait for endpoint enumeration or voice-program checks; there is no nested event loop; automatic diagnostics start after the first frame;
and features and state after a page's first visit remain consistent with the current contract.

### Phase C: Isolate audio from control

PERF-001 code, queue, barrier, shutdown, and reconnect checks are complete. Remaining live RC003 short speech,
long speech, rapid consecutive sessions, disconnect/reconnect, and sleep recovery cannot be replaced by automated tests, and currently can only be written as
"checkpoint pending live test".

### Phase D: Low-risk small items

Handle PERF-006. Log async, a native Python extension, and a global asyncio/QThread rewrite should be opened as a project only when new
measurement evidence appears.

## 7. Suggested performance gates

The following are targets for later optimization, not acceptance conclusions already passed in this round:

- Ordinary GUI-thread slots: do not run a system, disk, or cross-process query that can be expected to exceed 16 ms;
- Settings first screen: record P50/P95 for source and frozen program separately; do not present off-screen results as a real first frame;
- Audio: keep underflow continuously at 0, do not drop control events in a normal session, and keep queue depth and oldest-block age bounded;
- `AUDIO_STOP`: must not overtake already-received audio of the same generation; host-shortcut finish must not precede the playback barrier;
- Application actions: a cache-hit path only checks that the target exists and makes the launch call; it does not rescan the Start Menu;
- Long-running use: thread count, private working set, and queue watermarks over an 8-hour bridge must not grow in one direction continuously.

## 8. Comparable implementations and official references

- [Qt Quick performance recommendations](https://doc.qt.io/qt-6/qtquick-performance.html): emphasizes asynchrony,
  worker threads, and the QML Profiler, and explicitly advises against using a nested `QEventLoop` to avoid blocking.
- [QML Loader](https://doc.qt.io/qt-6/qml-qtquick-loader.html): supports on-demand instantiation and cross-frame
  asynchronous creation, suitable for delaying construction of hidden pages.
- [Qt for Python QThread](https://doc.qt.io/qtforpython-6/PySide6/QtCore/QThread.html):
  the official worker-object + queued-signal pattern can replace synchronously waiting for a background thread.
- [Python cProfile](https://docs.python.org/3/library/profile.html) and
  [`-X importtime`](https://docs.python.org/3/using/cmdline.html): used for run-path and
  cold-start import analysis respectively; do not treat profiler output as a microbenchmark.
- [Python QueueHandler/QueueListener](https://docs.python.org/3/library/logging.handlers.html):
  consider moving handler work to a separate thread only after measurement shows log I/O blocking a hot path.
- [python-sounddevice Stream API](https://python-sounddevice.readthedocs.io/en/latest/api/streams.html)
  and the official [play_long_file.py](https://github.com/spatialaudio/python-sounddevice/blob/master/examples/play_long_file.py):
  show the difference between a blocking write and a callback, and a structure that pre-buffers with a bounded queue while the callback only takes ready blocks.
- [PortAudio callback rules](https://portaudio.com/docs/v19-doxydocs/writing_a_callback.html):
  a callback must not perform allocation, I/O, locks, or system calls that may block without bound.
- [Bleak Client](https://bleak.readthedocs.io/en/latest/api/client.html): a comparable Python BLE
  client uses an asyncio lifecycle and a notification callback, and supports decoupling notification receipt from later processing; this project's
  current direction of quickly enqueueing from a native WinRT callback is consistent with that.
- [PyInstaller operating mode](https://pyinstaller.org/en/stable/operating-mode.html): this project
  continues to use one-dir, avoiding extraction of dependencies at one-file startup.

## 9. Element-navigation performance appendix

Element navigation has already entered button mapping through the "Element navigation" switch, and currently runs inside the desktop main process.
Measurements from the old companion process cannot be used as a current process-isolation or performance guarantee. The bridge thread submits requests; the Qt event loop
carries navigation scans and UI actions. Target-window enumeration, UIA tree walks, and cross-process property reads still need their cost controlled;
you cannot claim that navigation stutter will not affect the settings window. The current architecture is in `WINDOWS-ARCHITECTURE-LEDGER.md`.

Microsoft states clearly that per-element, per-property reads generate a large number of cross-process calls; use
[UI Automation cache requests](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-cachingforclients)
to obtain needed properties and Control Patterns in batches, and refresh the snapshot from UI change events. UIA calls should also
run on a separate non-UI thread, following the
[UI Automation threading rules](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-threading).
Later optimization should first reduce repeated property reads, shorten main-thread window enumeration, and control the momentary
bitmap cost of high-resolution visual fallback. These recommendations apply only to element navigation; they are not measurement conclusions for the BLE, button, or audio main chain.
The current implementation already caches Quicker association state by file signature, caches process names briefly, and reduced a full enumeration of associated floating windows
to about once per second; a forced extra check runs only when the old cache is about to judge the foreground as an unrelated window, so that a performance optimization
is not traded for an incorrect exit.
