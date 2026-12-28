# Mobile Controller wire contract (v1)

Only Bluetooth Classic RFCOMM with enforced link authentication and encryption
is supported. The Android client connects via the service UUID
`34887e25-a743-4d02-84c3-19f19d8cca32`. The Windows server addresses a peer using
the authenticated socket's Bluetooth address, not a claim from its messages.
The host starts disabled. The desktop user explicitly enables it and approves
a device observed during a fresh invitation. Android system pairing is separate.
A phone can save A/B/C; only the currently connected target can receive actions.
Windows currently admits one mobile data socket at a time on this v1 service.
Multi-device control uses a separate v2 service and does not extend this hello.
See [Control plane v2](#control-plane-v2-multi-device).

Each packet = 4 bytes of unsigned big-endian JSON payload length, then the
payload. Length is 2–8192, UTF-8 JSON object, `v` is integer 1. The first
packet is `{"v":1,"type":"hello"}`. Server returns `denied` or `ready` with
`session`, `profile` and `capabilities`. The phone does not supply the source
address or pick the session. For each subsequent client packet, include the
exact `session` plus gap-free integer `seq` starting at 1. Unrecognized IDs,
out-of-range data, old sessions, out-of-sequence packets or expired leases
fail closed. A traffic or heartbeat interval must be comfortably below the
1.65-second receive lease, which also applies to incomplete frames.

### Reconnecting to an approved receiver

A host that supports recovery adds a `resume_token` to `ready`. It is an
opaque 64-character lowercase hexadecimal value and is held only by the
current Android service. A retry may send exactly
`{"v":1,"type":"hello","resume_token":"<token>"}` on a new secure RFCOMM
socket to the same bonded computer. A manual connection still sends the
original two-field hello. Legacy peers continue to use manual connection.

The host checks current authorization, the OS Bluetooth peer identity, the
persisted device authorization generation and the receiver's recovery
generation. Pause, resume, revoke, reapproval and emergency stop invalidate
earlier credentials. An invalid retry receives `denied`. A successful
handshake starts a new session, sequence and input queue. No previous
movement, button state or recording is replayed. Android ends the bounded
retry sequence when the controller leaves the foreground, changes computer
locks the screen or stops the session. Adapter-off waiting is bounded
separately from the six RFCOMM attempts and does not consume them. The
adapter's ON state permits a secure socket attempt; SDP, socket connection and
the authorized hello must still complete. Temporary transport errors may
retry, but missing permission, confirmed missing pairing and an explicit
receiver denial end recovery.

The receiver records a dirty shutdown marker before opening transport. Only
verified cleanup clears it. On restart a dirty marker requires the desktop
user to enable the receiver and Android to connect manually. Restore the
pre-upgrade settings backup if rolling back to a host that does not support
the new private settings schema. Leave receiver enablement off during rollback
and reauthorize locally before allowing mobile control.

| Type | Extra fields | Meaning |
|---|---|---|
| ping | — | Reply pong; no input. |
| action | id, expected? | One tap from the shared catalog. With `expected`, the host executes only if the resolved action matches that catalog ID. A mismatch returns `action_mapping_changed` without input. Without it, the host uses the current mapping. Windows opens its native Task View for the resolved `window.switch_app` action. See the Task View error below. No raw keycode, script, clipboard data or path. |
| move, scroll | dx, dy | Integer delta (down/right positive). Absolute delta ≤128 for motion, ≤8 for scroll. |
| drag | enabled | Acquire/release this source's left-button hold, if the host advertises drag. |
| voice_start | request, profile? | After host acceptance, `voice_ready` identifies the request; do not open the phone mic before it. |
| voice_data | request, pcm | Standard base64 of 2–1920 even bytes, 16 kHz mono PCM16 LE. Bounded realtime byte budget. |
| voice_end, voice_cancel | request | Complete or cancel only that active request. No auto restart or replay. |
| config_get | — | Read this source's effective profile. |
| config_update | revision, bindings | Compare current revision, allowlisted mappings only; literal direction keys are protected. |

Windows 0.5.11 returns `error` with `code=task_view_open_failed` when the native
view cannot be opened safely. A valid session can retry on the unlocked desktop.
Older receivers can return `task_view_unavailable` or the generic `action_unavailable`.
The phone accepts both Task View error codes.

`profile` contains `revision` and `bindings`: a map of catalog button ID to an
allowed action, with unbound entries retaining their original action. Response
`profile` reflects the authoritative new state, `error/profile_conflict`
requires a refresh. A successful update increments the revision. While awaiting
that confirmation, Android ignores replies at or below the saved base revision.
The dedicated mouse buttons, Return and Send supply their ID as `expected`.
Older v1 hosts ignore this optional field and rely on the phone's confirmed mapping.
Voice refusal is represented by request-scoped
`voice_error`. The client can distinguish `voice_busy`, `voice_focus_changed`,
`voice_profile_unavailable`, `voice_route_unavailable`, `voice_limit` and
`voice_cleanup_unconfirmed`. Older hosts can return `voice_unavailable_or_busy`.
`voice_done` acknowledges completion of the host's delivery or cancellation and
cleanup for that request. The client knows which operation it requested. The
external IME controls recognition and insertion. The foreground application
determines the result of a delivered action. Packet logs omit raw audio,
session secrets and user text.

## Default compatibility path

The Windows host advertises dictation support. Each request still requires an
eligible foreground target, an available voice owner, a compatible WeType hold
shortcut and a usable VB-CABLE route. Native Edit and RichEdit fields use their
own focused window handle. For fields that share one native window, the host
compares the focused UI Automation element's runtime identity. A changed,
unavailable or stale identity cancels the request. The probe reads no field content.
Restart both the phone receiver and
physical remote bridge on the same ButtonPoint version after upgrading so they
share voice ownership. Omit `profile` or use `current` for the
active desktop voice configuration. The receiver holds up to 60 seconds of PCM
in memory. An explicit end starts delivery at speaking speed with the selected
voice slot's recording gain. Zero gain steps preserve the original sample
levels. The automatic setting uses a single gain for the utterance. Cancellation
during capture discards the buffer. Cancellation during delivery stops the
remaining audio. The client continues heartbeats and keeps Send disabled until
the request ends or the connection closes. A finished recording does not
generate Enter. Native mouse drag remains disabled on Windows. See the
[user guide](../../docs/guides/android-bluetooth-control.md) for hardware acceptance.

## Isolated realtime extension: `streaming_v2`

The outer framing, `v=1`, authenticated RFCOMM socket, session and gap-free `seq`
remain unchanged. This extension adds source sample identity on that same socket;
it does not create another audio connection. Windows advertises
`capabilities.voice_streaming_v2=true` only when the process was started with
`CLICKPILOT_REALTIME_DICTATION_QA=1` and the dictation backend is available.
The default is off. Restart both the receiver and physical bridge on the same
candidate version for a joint phone/RC003 test.

The updated Android entry selects `mode="streaming_v2"` in `voice_start` only
after that capability was advertised. Windows rejects an unsupported or disabled
mode with a request-scoped error, without silently using buffered delivery.
`voice_ready` must echo `mode="streaming_v2"`; Android does not open its microphone
without that confirmation. Legacy hosts and starts without a mode retain the
compatibility path above. A legacy success is not realtime QA evidence.

| Message | Required additional fields | Validation / behavior |
|---|---|---|
| `voice_start` | `mode="streaming_v2"` | A request ID cannot be reused within the connection. The existing request, authenticated device grant and connection session still own the operation. |
| `voice_data` | `frame_seq`, `sample_offset`, `sample_count` | Integers, with sequence and offset beginning at zero. Frames are contiguous; `sample_count * 2` equals the decoded PCM byte length. The usual 320-sample frame may end with a shorter valid frame. |
| `voice_end` | `frame_count`, `total_samples`, `source_cutoff_samples`, `pcm_sha256` | The source cutoff must equal the source total. Source frame count, total and lowercase SHA-256 must match the receiver's independent ledger. The digest covers the raw PCM16 LE before gain/resampling. |
| `voice_cancel` | No new fields | Immediately invalidate this job and pending audio. This remains valid after END, including while draining or cleaning up. No tail drain, whole-utterance replay or new session is implied. |

Android's capture owner freezes release time, maps an `AudioRecord` MONOTONIC
timestamp to a source sample cutoff, and clips a valid final partial read. It
enqueues those bytes before stopping/releasing the microphone. Only its
post-release callback may enqueue END. The transport separately compares its
queue ledger with the capture summary, then its single writer writes preceding
DATA before END. Capture ownership never waits for a socket send barrier.
Timestamp absence/inconsistency or failure to reach the cutoff within 250 ms is
an explicit failure; it cannot certify the received prefix as the complete
source. This is an API-derived capture boundary, not measured acoustic timing.

For a fixed-source hardware test, build Debug with `-PbuttonpointRealtimeQa=true`
and stage the fixture to the independent application's private
`files/realtime-qa.pcm`. The regular voice control still owns START, READY and
the single Bluetooth writer. This source requires `streaming_v2`, sends
16 kHz mono PCM16 LE at sample rate and releases automatically at the verified
file EOF. An early release or cancellation aborts the attempt. Android logs
`fixed_pcm_eof` evidence separately from microphone-derived `audio_timestamp`;
the END fields and receiver validation are unchanged. Without the fixture,
the QA package uses the regular microphone capture path.

END must be dispatched within a 1,500 ms send deadline (checked by the 250 ms
watchdog), otherwise the connection is retired. Cancellation removes pending
DATA/END and invalidates a frame already resolved by the writer but not yet
dispatched. A frame already handed to the socket cannot be recalled; CANCEL
follows it on the same ordered connection. Microphone cleanup still proceeds
independently. The existing provider-finish timeout remains a separate timeout.

The Windows production handler passes accepted frames to the shared realtime
core. `voice_ready` follows target/route preparation, verified virtual-microphone
capture, and writer readiness. Frames then reach the callback output during
the hold. The output budget is at most 500 ms of queued, in-flight and native
buffered PCM; the callback ring is 120 ms with 60 ms initial prebuffer. A normal
END verifies the source ledger before draining only remaining audio. A mismatch
aborts that request; frames already played during the hold cannot be retracted.
The existing 60-second sample cap applies.

Completion/error reports for an accepted v2 job include `mode` and a boolean
`cancelled`. Admission errors and errors for a noncurrent request need only their
existing request/code fields. `audio` contains receiver counts/digest, `source_verified`, and the
validated source summary if available. `playback` separately reports the
core's counts, `drained` and local state. No Bluetooth address, connection secret,
recognized text or raw audio is included. A normal completion requires a verified
END. An explicit cancellation can complete without a source summary. Android
ignores a delayed ordinary success while waiting for a cancellation confirmation.
The QA receiver logs only readiness, first DATA, verified END, cleanup-state
transitions and terminal audio summaries with monotonic timestamps and a local attempt counter; it does
not log each frame. These bounded records allow a device run to retain the
source/receive/playback comparison without recording user audio or text.

Errors include `voice_mode_unavailable`, `voice_mode_unsupported`,
`voice_request_reused`, `voice_sample_metadata`, `voice_sample_sequence`,
`voice_sample_mismatch`, `voice_duplicate_end`, `voice_data_after_end`,
`voice_source_end_missing`, `voice_playback_backlog` and `voice_playback_gap`.
Failed key/route/writer cleanup retains ownership and reports
`voice_cleanup_unconfirmed`; a new source cannot steal that ownership.

These replies establish local transport/audio state only. They do not prove that
Windows/WeType has cancelled recognition or cannot submit a late result to a
different control. Wrong-target and complete emergency-stop acceptance remain
separate formal release gates. See the
entry implementation checkpoint
for the next real-phone acceptance flow and evidence boundaries.

## Control plane v2 (multi-device)

Design record: [requirements](multi-device-control/requirements.md),
[architecture](multi-device-control/architecture.md),
[UI](multi-device-control/ui-spec.md). This section is the wire contract.
Product version numbers are not protocol versions.

### Transport

Bluetooth Classic RFCOMM with link authentication and encryption. Service UUID
`f3a1c0de-7b64-4e2a-9d10-6c8b5a4e2107`. The v1 UUID is unchanged and is not a
second owner.

Framing stays a 4-byte unsigned big-endian length plus one UTF-8 JSON object.
Length is 2–8192. `v` is the integer 2. The phone sends the first packet. Each
direction keeps its own gap-free `seq` starting at 1 after `ready`. Heartbeats
stay inside the existing 1.65-second receive lease.

The frame must be strict UTF-8 JSON with a single object root and unique
member names (including names written with JSON escapes). Invalid framing,
encoding, version, session, sequence, or required host fields retire the
corresponding phone connection. No other peer's connection is affected.
Sequences are positive integers up to 9,007,199,254,740,991. A handshake reply
has no sequence. JSON member order and legal whitespace have no meaning.

The Windows host names a phone by the authenticated socket address: 12
uppercase hex digits. It names itself by the local adapter address for that
listener and puts that value in `computerId`. A message field cannot replace
the socket identity. `session` is 32 lowercase hex characters chosen by
Windows. `requestId` is a lowercase UUID. `controlEpoch` is an integer. Zero
means this phone is not the active controller.

### Handshake

Phone hello, with no session and no seq:

```json
{"v":2,"type":"hello","role":"phone","proto":1,"capabilities":{"multi_online":true,"control_handoff":true,"control_epoch":true}}
```

`proto` 1 is this control contract. Host answer is `ready` or `denied`.

`ready` includes `session`, `computerId`, `displayName`, `controlEpoch`,
`active`, `admission` (`accepting` or `paused`), `admissionVersion`,
`profile`, `capabilities`, and an optional `resumeToken`. `active` is true
only when this authenticated phone owns the computer. A resume hello may add
`resume_token` under the same rules as v1. Resume starts a new session and
does not restore active control.

`denied` includes `code`: `unauthorized`, `admission_paused`,
`capacity_exceeded`, or `capability_insufficient`.

At most eight authorized online peers are kept per end. The next one is
denied with `capacity_exceeded`. The active peer is not dropped to make room.

### Control messages

Later packets include `v`, `type`, `session`, and `seq`. Unknown types are
rejected for that frame only.

| Type | Direction | Required fields | Result |
|---|---|---|---|
| `ping` | either | — | `pong`. No input. |
| `snapshot` | host to phone | `admission`, `admissionVersion`, `receiverState`, `controlEpoch`, `active` | `receiverState` is `idle`, `busy`, or `self`. No other phone's address is included. |
| `control_request` | initiator to target | `requestId`, `receiverState`, `controlEpoch`, `admissionVersion` | Records intent. The sender has already agreed. |
| `control_pending` | target to initiator | `requestId`, `result` | `result` is `awaiting_confirm` or `proceeding`. Confirm lasts 20 seconds on the target's monotonic clock and is not renewed. |
| `control_decision` | deciding end | `requestId`, `decision` | `accept`, `reject`, or `cancel`. One terminal decision. |
| `control_revoke` | coordinator to affected end | `requestId`, `controlEpoch`, `connectionId` | Asks that exact old epoch to drop input. |
| `control_revoke_ack` | affected end | `requestId`, `controlEpoch`, `invalidated` | True only if that epoch is no longer able to inject. |
| `control_commit` | coordinator | `requestId`, `controlEpoch`, `phoneId`, `computerId` | New epoch. Not yet permission to inject. |
| `control_ready` | each end | `requestId`, `controlEpoch` | Sent after local gates pass. |
| `control_result` | host to affected online ends | `requestId`, `result`, `controlEpoch`, `active` | `result` is `committed`, `rejected`, `cancelled`, `expired`, `failed`, or `superseded`. Optional `code`. |
| `control_sync` | either | `requestId` optional | Returns the current fact. Unknown expired ids do not create a new transaction. |
| `config_get` | phone to host | — | With `config_profile` advertised, returns `profile` for the authenticated phone on this computer. |
| `config_update` | phone to host | `revision`, `bindings` | Compare and update that profile. A `profile` reply has `updated:true` on success. Conflict returns the authoritative profile, `updated:false` and `code:profile_conflict`. |

A phone advertises `computer_initiated_control` in its hello when it can receive a host offer. The host binds its `control_request` to that exact session. The phone uses its local active grant to decide whether to accept automatically or show the request. Only that session's decision advances the offer.

Idle targets move from request to reserve without a second confirmation. Busy
targets stay on the old relationship until `accept`. Reject, cancel, and the
20-second deadline leave the old relationship in place. The commit window is
3 seconds. If the old epoch is not proven invalid, the result is `failed` and
new input stays closed.

A late accept cannot approve a cancelled or expired request. A late cancel
cannot undo `committed`. Duplicate decisions return the same result and do
not show success again.

### Input

`action`, `move`, `scroll`, `drag`, and the existing `voice_*` payloads keep
their v1 fields and add `controlEpoch`. V2 actions apply the same saved device bindings as v1. With `expected`, a different mapped action returns `action_mapping_changed` and injects nothing. The host runs one only when the
authenticated phone is the owner and the epoch matches. Otherwise it returns
`error` with `code=stale_control` and injects nothing. `drag` stays disabled
unless the host's `capabilities.drag` is true. Current Windows native phone
drag remains false.

Voice handoff adds one failure code, `voice_barrier_unconfirmed`. The phone
cannot set that barrier. While a voice request is in flight, the host commits
the new relationship only after that request is cancelled or finished and the
local voice owner is free. Otherwise the handoff fails and neither a new
pointer stream nor a new voice session starts. Text already inside the
external IME is not claimed to be rolled back. Old recognition cannot be
redirected to the new target.

Other error codes: `transaction_busy`, `request_expired`, `state_changed`,
`peer_unreachable`, `handoff_failed`, `confirm_unavailable`.

### What v1 still does

A v1 phone on the old UUID keeps today's single-connection behavior only when
this computer has no v2 active relationship, admission is `accepting`, and
that v1 socket is the only mobile data socket. If a v2 relationship is
active, v1 input is rejected and the interface says an upgrade is required.
The v1 socket may stay connected. v2 code must not add fields to a v1 hello.

## LAN TLS/TCP + Bonjour transport contract (Apple / cross-platform)

iOS does not expose Bluetooth Classic RFCOMM to third-party apps without MFi.
To support iOS alongside Windows and macOS desktop hosts without downgrading
the security model, ButtonPoint adds a **LAN TLS/TCP + Bonjour** transport
that carries the exact same outer framing and payload semantics as v1/v2 above.

### Framing, payloads, and failure semantics

- **Outer framing**: Unchanged 4-byte unsigned big-endian payload length
  (`2..8192` bytes) followed by UTF-8 JSON (`v=1` or v2 handoff fields),
  including `hello`, `ready`, `resume_token`, gap-free `seq`, `action`, `move`
  (`|dx|,|dy| <= 128`), `scroll` (`|dx|,|dy| <= 8`), `drag`, `voice_*`
  (`streaming_v2` 16 kHz mono PCM16 LE), and `config_*`.
- **Receive lease & fail-closed**: The 1.65-second receive lease (including
  incomplete frames), duplicate-key / non-JSON-constant rejection, out-of-order
  `seq` rejection, `dirty_shutdown` recovery gate, and strict log redaction
  (no raw audio, session secrets, pairing codes, or user text) apply identically.

### Discovery and fallback

- Desktop hosts advertise `_buttonpoint._tcp.` via Bonjour/mDNS when mobile
  control is explicitly enabled.
- iOS clients declare `NSLocalNetworkUsageDescription` and
  `NSBonjourServices` (`_buttonpoint._tcp`).
- If Local Network discovery is unavailable or denied, the client supports
  manual `host:port` entry or QR code pairing without weakening TLS identity
  verification.

### Strong peer identity binding (mutual TLS + 60-second invitation)

On RFCOMM, the host identifies a peer solely from the OS-authenticated socket's
Bluetooth address. On LAN TLS, peer identity is anchored with equivalent rigor:

1. **Device-scoped keys**: Each host and mobile client generates a persistent
   ECDSA P-256 or Ed25519 self-signed X.509 certificate stored in platform
   secure storage (Apple Keychain on macOS/iOS, DPAPI/credential store on
   Windows).
2. **Mandatory TLS 1.3 mTLS**: Every data socket requires TLS 1.3 mutual
   authentication. The canonical peer identity is derived exclusively from the
   verified TLS peer certificate SHA-256 digest formatted as
   `tls-sha256:<64-lowercase-hex>`. Self-reported JSON IDs are never trusted.
3. **60-second invitation & out-of-band confirmation**:
   - The host starts disabled. When the desktop user opens a 60-second
     invitation window, the host displays a one-time 6-digit pairing code and
     optional QR payload (`host`, `port`, `host_cert_sha256`, `nonce`).
   - During invitation handshake, the client verifies `host_cert_sha256` (from
     QR or user-confirmed short authentication string derived from
     `SHA-256(host_cert_sha256 || client_cert_sha256 || nonce)`) and presents
     its client certificate plus the one-time pairing code.
   - Only after explicit desktop approval do both sides pin each other's
     `tls-sha256:<64-hex>` fingerprint.
4. **Post-approval sessions & revocation**:
   - Subsequent connections enforce exact pinned certificate match on both ends.
   - Pause, revoke, reapproval, emergency `Stop`, and `dirty_shutdown`
     immediately invalidate `resume_token` and close active TLS sockets with
     zero action replay.

### Excluded and deferred transports

- **BLE L2CAP CoC** is reserved for a future offline-capable transport phase
  using the same `TransportPeer` abstraction and equivalent cryptographic
  identity binding.
- **BLE HOGP** is explicitly excluded from the ButtonPoint protocol contract
  because it cannot carry 16 kHz voice streams, button-mapping sync, or
  session-scoped authorization.
