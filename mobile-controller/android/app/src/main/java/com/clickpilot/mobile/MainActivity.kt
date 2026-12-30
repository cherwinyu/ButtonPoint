package com.clickpilot.mobile

import android.Manifest
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.content.Intent
import android.content.ComponentName
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.os.IBinder
import android.os.PowerManager
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.provider.Settings
import android.media.AudioManager
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.ViewModel
import com.clickpilot.mobile.control.ComputerStore
import com.clickpilot.mobile.control.ControlCoordinator
import com.clickpilot.mobile.control.ControlEntry
import com.clickpilot.mobile.control.ReadyCapabilities
import com.clickpilot.mobile.skin.*
import androidx.core.content.edit
import androidx.core.net.toUri
import kotlinx.coroutines.delay
import org.json.JSONObject
import java.util.UUID
import kotlin.math.roundToInt

data class Action(val id: String, val label: String, val group: String)
data class SavedTarget(val name: String = "", val address: String = "")

internal data class RemoteProfile(
    val revision: Int = -1,
    val bindings: Map<String, String> = emptyMap(),
    private val minimumRevision: Long = 0
) {
    // A config_get queued before our save can return the old revision first.
    fun awaitingSave() = copy(revision = -1, minimumRevision = revision.toLong() + 1)

    fun awaitingRefresh() = copy(revision = -1, minimumRevision = maxOf(minimumRevision, revision.toLong()))

    fun receive(nextRevision: Int, nextBindings: Map<String, String>): RemoteProfile? {
        if (nextRevision < minimumRevision || nextRevision < revision) return null
        return RemoteProfile(nextRevision, nextBindings)
    }

    fun permitsLiteral(id: String) = revision >= 0 && (bindings[id] ?: id) == id
}

private val taskViewErrors = setOf("task_view_open_failed", "task_view_unavailable")
private const val VOICE_BARRIER_UNCONFIRMED = "voice_barrier_unconfirmed"

internal fun receiverErrorResource(code: String): Int =
    if (code in taskViewErrors) R.string.task_view_error else R.string.receiver_error

internal fun controlConnectionErrorResource(code: String): Int = when (code) {
    "unauthorized" -> R.string.control_authorization_required
    "capacity_exceeded" -> R.string.control_capacity_full
    "capability_insufficient" -> R.string.control_incompatible
    else -> R.string.control_connect_failed
}

internal fun voiceErrorResource(code: String): Int = when (code) {
    "voice_busy" -> R.string.voice_busy
    "voice_route_unavailable" -> R.string.voice_route
    "voice_focus_changed" -> R.string.voice_focus
    "voice_profile_unavailable" -> R.string.voice_profile
    "voice_cancelled" -> R.string.voice_cancel_done
    "voice_request_limit" -> R.string.voice_request_limit
    "voice_limit" -> R.string.voice_limit
    "voice_cleanup_unconfirmed" -> R.string.voice_cleanup
    VOICE_BARRIER_UNCONFIRMED -> R.string.voice_previous_unconfirmed
    "voice_playback_gap", "voice_playback_backlog", "voice_backpressure",
    "voice_drain_timeout" -> R.string.voice_playback_interrupted
    else -> R.string.voice_unavailable
}

internal fun controlSwitchErrorResource(snapshot: ControlCoordinator.Snapshot?): Int? =
    if (snapshot?.phase == ControlCoordinator.Phase.FAILED && snapshot.code == VOICE_BARRIER_UNCONFIRMED) {
        R.string.control_voice_previous_unconfirmed
    } else null

// A configuration change recreates the screen and replays the idle service status.
// Keep only a local message ID for the last failed attempt, never a session or peer text.
internal class ControlRetryNotice : ViewModel() {
    val message = mutableStateOf<Int?>(null)
    var resource by message
}

class MainActivity : ComponentActivity(), BluetoothClient.Listener {
    private val retryNotice by viewModels<ControlRetryNotice>()
    private lateinit var client: BluetoothClient
    private var service by mutableStateOf<RemoteSessionService?>(null)
    private var bound = false
    private var connectionPhase by mutableStateOf(ConnectionPhase.DISCONNECTED)
    private var notificationsVisible by mutableStateOf(true)
    private val notifyPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        notificationsVisible = service?.notificationsVisible() == true
    }
    private val binding = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            val connected = (binder as RemoteSessionService.LocalBinder).service
            client = connected.client
            service = connected
            connected.installControlComputers(computers, viewedAddress)
            refreshControlState()
            if (foreground) attachSession(connected)
        }
        override fun onServiceDisconnected(name: ComponentName) {
            if (service != null) cancelOwnedInput(getString(R.string.input_disconnected))
            service = null
            refreshControlState()
            ready = false
            connectionPhase = ConnectionPhase.DISCONNECTED
        }
    }
    private val capture by lazy { PcmCapture(this) }
    private val qaSourceFile by lazy { java.io.File(filesDir, "realtime-qa.pcm") }
    private var fixedQaRequest: String? = null
    private var fixedQaTiming: FixedSourceTiming? = null
    private val voiceLock = Any()
    private var foreground = false
    private var voiceRequest by mutableStateOf<String?>(null)
    private var releasedAtNanos: Long? = null
    private val endNormally get() = releasedAtNanos != null
    private var startedAt = 0L
    private var requestedAt = 0L
    private var voiceReachedLimit = false
    private var actions = emptyList<Action>()
    private var computers by mutableStateOf(emptyList<ComputerStore.Computer>())
    private var viewedAddress by mutableStateOf<String?>(null)
    private var controlView by mutableStateOf<ControlCoordinator.Snapshot?>(null)
    private var openingSwitch by mutableStateOf<String?>(null)
    private var onlineComputers by mutableStateOf<Map<String, String>>(emptyMap())
    private val activeComputerId: String?
        get() = controlView?.active?.computerId
            ?: service?.target?.saved?.address?.takeIf { ready }?.let(ComputerStore::computerId)
    private var page by mutableIntStateOf(0)
    private var ready by mutableStateOf(false)
    private var voiceCapable by mutableStateOf(false)
    private var dragCapable by mutableStateOf(false)
    private var status by mutableStateOf("")
    private var voice by mutableStateOf(VoiceState.IDLE)
    private var elapsed by mutableIntStateOf(0)
    private var drag by mutableStateOf(false)
    private var bonded by mutableStateOf(emptyList<BluetoothDevice>())
    private var bluetoothEnabled by mutableStateOf(false)
    private var pairingAddress by mutableStateOf<String?>(null)
    private var mappingRoute by mutableStateOf<ProfileRoute?>(null)
    private var pendingMapping by mutableStateOf<ProfileRoute?>(null)
    private var mappingRoutes by mutableStateOf<Map<String, ProfileRoute>>(emptyMap())
    private var keySounds by mutableStateOf(false)
    private var keyHaptics by mutableStateOf(true)
    private var strength by mutableStateOf(FeedbackStrength.MEDIUM)
    private var soundLevel by mutableIntStateOf(5)
    private val keyFeedback by lazy { KeyFeedback(applicationContext) }
    private var pendingRemoval by mutableStateOf<String?>(null)
    private val preferences by lazy { getSharedPreferences("targets", MODE_PRIVATE) }
    private var deniedPermission by mutableStateOf<String?>(null)
    private val permissionRequest = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { results ->
        if (results.isNotEmpty()) {
            deniedPermission = results.entries.firstOrNull { !it.value }?.key
            status = if (deniedPermission == null) getString(R.string.permission_granted) else ""
        }
        refreshBonded()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt("page", page)
        outState.putString("deniedPermission", deniedPermission)
    }

    override fun attachBaseContext(newBase: android.content.Context) {
        super.attachBaseContext(AppLanguage.localizedContext(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        page = savedInstanceState?.getInt("page", 0)?.coerceIn(0, 3) ?: 0
        deniedPermission = savedInstanceState?.getString("deniedPermission")
        enableEdgeToEdge(navigationBarStyle = SystemBarStyle.dark(0xFF161616.toInt()))
        actions = assets.open("action_catalog/actions.json").bufferedReader().use { reader ->
            ActionCatalog.load(reader.readText()).map { Action(it.getString("id"), getString(actionLabelResource(it.getString("id"))), it.getString("group")) }
        }
        require(actions.size == 31 && actions.map { it.id }.toSet().size == 31)
        loadComputers()
        keySounds = preferences.getBoolean("keySounds", false)
        keyHaptics = preferences.getBoolean("keyHaptics", true)
        strength = FeedbackStrength.fromPreference(preferences.getString("feedbackStrength", null))
        soundLevel = preferences.getInt("keySoundLevel", 5).coerceIn(1, 5)
        volumeControlStream = AudioManager.STREAM_RING
        setContent { MobileUi() }
    }

    override fun onStart() {
        super.onStart()
        bound = bindService(Intent(this, RemoteSessionService::class.java), binding, BIND_AUTO_CREATE)
    }
    private fun canCreateInput() = foreground && hasWindowFocus() && getSystemService(PowerManager::class.java)?.isInteractive == true
    private fun attachSession(connected: RemoteSessionService) {
        refreshControlState()
        connected.attach(this)
        synchronized(voiceLock) {
            voiceRequest = client.pendingVoiceRequest()
            releasedAtNanos = null
            voice = if (voiceRequest == null) VoiceState.IDLE else VoiceState.CANCELING
            requestedAt = SystemClock.elapsedRealtime()
        }
        connected.refreshNotification()
        notificationsVisible = connected.notificationsVisible()
        client.setInputEnabled(canCreateInput())
    }
    override fun onResume() {
        super.onResume()
        foreground = true
        deniedPermission?.let { if (checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED) deniedPermission = null }
        refreshBonded()
        service?.let(::attachSession)
    }
    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (service?.owns(this) == true) {
            if (!hasFocus && (voiceRequest != null || drag)) cancelOwnedInput(getString(R.string.focus_lost))
            client.setInputEnabled(hasFocus && canCreateInput())
        }
    }
    override fun onPause() {
        foreground = false
        if (service?.owns(this) == true) {
            cancelOwnedInput(getString(R.string.left_foreground))
            service?.detach(this, retryNotice.message)
        }
        ready = false
        super.onPause()
    }
    override fun onStop() {
        keyFeedback.close()
        service?.detach(this)
        if (bound) unbindService(binding)
        bound = false
        service = null
        refreshControlState()
        super.onStop()
    }

    private fun hasBluetoothPermission() = Build.VERSION.SDK_INT < 31 || checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED
    private fun refreshBonded() {
        bluetoothEnabled = false
        if (!hasBluetoothPermission()) { bonded = emptyList(); return }
        try {
            val adapter = getSystemService(BluetoothManager::class.java)?.adapter
            bluetoothEnabled = adapter?.isEnabled == true
            bonded = adapter?.bondedDevices?.sortedBy { it.name ?: it.address }.orEmpty()
        } catch (_: SecurityException) { bonded = emptyList(); status = getString(R.string.bluetooth_revoked) }
    }
    private fun askBluetooth() {
        if (Build.VERSION.SDK_INT >= 31) permissionRequest.launch(arrayOf(Manifest.permission.BLUETOOTH_CONNECT))
    }
    private fun choosePairedComputer(replace: String = "") {
        if (replace.isEmpty() && computers.size >= ComputerStore.CAPACITY) {
            status = getString(R.string.computer_capacity, ComputerStore.CAPACITY)
            return
        }
        if (!hasBluetoothPermission()) { askBluetooth(); return }
        refreshBonded()
        pairingAddress = replace
    }

    private fun connectLegacy(computer: ComputerStore.Computer) {
        if (!foreground || controlView?.active != null) return
        retryNotice.resource = null
        if (!hasBluetoothPermission()) { askBluetooth(); return }
        refreshBonded()
        val device = bonded.firstOrNull { it.address.equals(computer.address, ignoreCase = true) }
        if (device == null || !bluetoothEnabled) {
            status = if (bluetoothEnabled) getString(R.string.choose_paired) else getString(R.string.enable_bluetooth)
            return
        }
        cancelOwnedInput(getString(R.string.switch_connection))
        ready = false
        status = getString(R.string.await_auth)
        service?.connect(device, computer.order, SavedTarget(computer.alias, computer.address))
        requestNotificationPermissionIfNeeded()
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED &&
            !preferences.getBoolean("askedForNotifications", false)) {
            preferences.edit { putBoolean("askedForNotifications", true) }
            notifyPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    private fun viewComputer(address: String?) {
        if (viewedAddress != address) retryNotice.resource = null
        viewedAddress = address
        preferences.edit { putString("viewed_computer_address", address) }
        if (address != null) service?.coordinator?.view(address)
    }

    private fun savedComputer(id: String?): ComputerStore.Computer? =
        id?.let(ComputerStore::computerId)?.let { computer ->
            computers.firstOrNull { ComputerStore.computerId(it.address) == computer }
        }

    private fun safeDeviceName(device: BluetoothDevice): String = try { device.name ?: getString(R.string.unnamed) } catch (_: SecurityException) { getString(R.string.permission_revoked) }

    private fun saveTarget(device: BluetoothDevice, replace: String) {
        val target = try { SavedTarget(device.name ?: getString(R.string.bluetooth_computer), device.address) }
        catch (_: SecurityException) { status = getString(R.string.bluetooth_revoked); pairingAddress = null; return }
        val existing = savedComputer(target.address)
        if (existing != null && replace != existing.address) {
            status = getString(R.string.computer_already_saved)
            pairingAddress = null
            return
        }
        if (replace.isEmpty()) {
            if (computers.size >= ComputerStore.CAPACITY) {
                status = getString(R.string.computer_capacity, ComputerStore.CAPACITY)
                pairingAddress = null
                return
            }
            persistComputers(ComputerStore.add(computers, target.address, target.name))
            if (viewedAddress == null) viewComputer(target.address)
        } else if (savedComputer(replace) != null && replace != target.address) {
            retireSavedComputer(replace, getString(R.string.device_changed))
            persistComputers(ComputerStore.changeAddress(computers, replace, target.address))
            if (viewedAddress == replace) viewComputer(target.address)
        }
        pairingAddress = null
    }

    private fun persistComputers(records: List<ComputerStore.Computer>) {
        computers = records
        preferences.edit { putString("computers_schema2", ComputerStore.save(records)) }
        service?.installControlComputers(records, viewedAddress)
        refreshControlState()
    }

    private fun retireSavedComputer(address: String, reason: String) {
        retryNotice.resource = null
        val connected = service ?: return
        val computer = ComputerStore.computerId(address)
        if (computer != null && computer == activeComputerId) {
            cancelOwnedInput(reason)
            ready = false
        }
        if (connected.coordinator.snapshot().active == null &&
            connected.target?.saved?.address.equals(address, ignoreCase = true)) {
            connected.disconnect()
        } else {
            connected.client.removeControlComputer(address)
        }
    }

    private fun cancelOwnedInput(reason: String) {
        client.cancelMotion()
        synchronized(voiceLock) {
            capture.cancel()
            if (client.isReady()) {
                voiceRequest?.let { cancelVoice(it, reason) }
            } else {
                finishFixedQaTiming("connection_closed")
                voiceRequest = null
                releasedAtNanos = null
                voice = VoiceState.IDLE
            }
        }
        if (drag) client.drag(false)
        drag = false; status = reason
    }
    private fun finishFixedQaTiming(reason: String) {
        fixedQaTiming?.finish(reason)
        fixedQaTiming = null
        fixedQaRequest = null
    }

    private fun cancelVoice(request: String, reason: String) {
        if (voice == VoiceState.CANCELING) return
        releasedAtNanos = null
        capture.cancel()
        voice = VoiceState.CANCELING
        status = reason
        requestedAt = SystemClock.elapsedRealtime()
        client.voiceCancel(request)
    }
    override fun onStatus(status: String) {
        if (status != "disconnected") retryNotice.resource = null
        connectionPhase = when (status) {
            "ready" -> if (client.isReady()) ConnectionPhase.READY else ConnectionPhase.DISCONNECTED
            "connecting", "reconnecting" -> ConnectionPhase.CONNECTING
            else -> ConnectionPhase.DISCONNECTED
        }
        ready = status == "ready" && foreground && client.isReady()
        refreshControlState()
        if (!ready && controlView?.active == null) { voiceCapable = false; dragCapable = false }
        if (!ready) cancelOwnedInput(getString(R.string.input_disconnected))
        this.status = when (status) {
            "ready" -> ""
            "connecting" -> getString(R.string.connecting_auth)
            "reconnecting" -> getString(R.string.reconnecting_auth)
            "error:resume_denied" -> getString(R.string.resume_denied)
            "error:resume_exhausted" -> getString(R.string.resume_exhausted)
            "disconnected", "closed" -> ""
            "error:denied" -> getString(R.string.denied)
            "error:bluetooth_permission" -> getString(R.string.bluetooth_revoked)
            "error:device_not_bonded" -> getString(R.string.connect_pairing_error)
            "error:voice_timeout" -> getString(R.string.connect_voice_timeout)
            "error:timeout" -> getString(R.string.connect_timeout)
            "error:write_failed", "error:read_or_connect_failed", "error:socket_unavailable" -> getString(R.string.connect_io_error)
            "error:send_queue_full" -> getString(R.string.connect_queue_full)
            "error:foreground_service" -> getString(R.string.session_start_failed)
            else -> getString(R.string.connection_failed, status)
        }
    }
    override fun onMessage(message: JSONObject) {
        when (message.optString("type")) {
            "screen_off" -> cancelOwnedInput(getString(R.string.focus_lost))
            "control_state" -> refreshControlState()
            "control_connect_failed" -> {
                refreshControlState()
                val failure = controlConnectionErrorResource(message.optString("code"))
                retryNotice.resource = failure.takeIf { !ready && controlView?.active == null }
                status = if (retryNotice.resource == null) getString(failure) else ""
            }
            "ready" -> {
                retryNotice.resource = null
                ready = foreground && client.isReady()
                refreshControlState()
                status = ""
                val active = service?.coordinator?.snapshot()?.active
                if (ReadyCapabilities.applies(message, active?.computerId, active?.generation)) {
                    voiceCapable = message.optJSONObject("capabilities")?.optBoolean("voice", false) == true
                    dragCapable = message.optJSONObject("capabilities")?.optBoolean("drag", false) == true
                }
            }
            "profile" -> {
                val route = profileReplyRoute(message)
                if (route != null && (route == pendingMapping || route == mappingRoute ||
                        (route is ProfileRoute.Legacy && deniedPermission == null))) {
                    status = getString(if (message.optString("code") == "profile_conflict") R.string.profile_conflict_refreshed
                        else R.string.profile_synced)
                    if (pendingMapping == route) pendingMapping = null
                }
            }
            "profile_invalid" -> status = getString(R.string.profile_invalid)
            "voice_ready" -> synchronized(voiceLock) {
                val request = voiceRequest ?: return
                if (!VoiceHostReceipts.matches(
                    message, request, foreground, ready, voice == VoiceState.WAITING, capture.isBusy(), client.controlGeneration(),
                )) return
                val release = releasedAtNanos
                voice = if (release == null) VoiceState.STARTING else VoiceState.STOPPING
                val fixed = fixedQaRequest == request
                val captureTiming = fixedQaTiming.takeIf { client.isStreamingVoice(request) }
                if (fixed) android.util.Log.i("ButtonPointRealtimeQA", "ready_ns=" + System.nanoTime())
                val accepted = VoiceHostReceipts.onReady(
                    message, client, capture, request, foreground, ready, true,
                    client.controlGeneration(),
                    onStarted = { runOnUiThread {
                    synchronized(voiceLock) {
                        if (voiceRequest == request && voice == VoiceState.STARTING && foreground) {
                            voice = VoiceState.RECORDING; startedAt = SystemClock.elapsedRealtime(); elapsed = 0
                            feedback(allowSound = false)
                        }
                    }
                } }, onFrame = { pcm -> synchronized(voiceLock) {
                    voiceRequest == request && voice != VoiceState.CANCELING && client.voiceData(request, pcm)
                } }, onEnded = { error, source ->
                    val callbackAt = if (captureTiming != null) System.nanoTime() else 0L
                    runOnUiThread {
                        synchronized(voiceLock) {
                            if (voiceRequest == request && voice != VoiceState.CANCELING) {
                                val fixedReleased = fixed && source?.cutoffMethod == FIXED_PCM_CUTOFF
                                if (error == null && (endNormally || fixedReleased) && source != null) {
                                    captureTiming?.mark('H', 0, 0, callbackAt, System.nanoTime())
                                    if (client.voiceEnd(request, source)) {
                                        voice = VoiceState.FINISHING; requestedAt = SystemClock.elapsedRealtime()
                                    } else {
                                        cancelVoice(request, getString(R.string.voice_end_failed))
                                    }
                                } else {
                                    cancelVoice(request, error ?: getString(R.string.voice_cancelled))
                                }
                            }
                        }
                    }
                }, preciseCutoff = client.isStreamingVoice(request), fixedQaFile = qaSourceFile.takeIf { fixed },
                    timing = captureTiming, releasedAtNanos = release)
                if (!accepted) cancelVoice(request, getString(R.string.mic_cleanup))
            }
            "voice_done", "voice_error" -> synchronized(voiceLock) {
                val generation = client.controlGeneration()
                if (message.has("connectionGeneration") && generation != null &&
                    message.optInt("connectionGeneration") != generation) return
                if (message.optString("request") == voiceRequest) {
                    val cancelled = voice == VoiceState.CANCELING || message.opt("cancelled") == true
                    finishFixedQaTiming(when {
                        voice == VoiceState.CANCELING -> "cancelled"
                        message.optString("type") == "voice_error" -> "host_error"
                        cancelled -> "cancelled"
                        else -> "completed"
                    })
                    capture.cancel(); voiceRequest = null; releasedAtNanos = null; voice = VoiceState.IDLE
                    status = if (message.optString("type") == "voice_done") {
                        getString(when {
                            cancelled -> R.string.voice_stopped
                            voiceReachedLimit -> R.string.voice_limit
                            else -> R.string.voice_done
                        })
                    } else getString(voiceErrorResource(message.optString("code")))
                }
            }
            "error" -> {
                val code = message.optString("code", "unknown")
                val route = profileReplyRoute(message)
                if (route is ProfileRoute.Control && route.address != activeComputerId) {
                    if (route == pendingMapping || route == mappingRoute) {
                        status = getString(receiverErrorResource(code), code)
                        if (pendingMapping == route) pendingMapping = null
                    }
                    return
                }
                status = when (code) {
                    "profile_conflict", "action_mapping_changed" -> getString(R.string.profile_changed)
                    "action_unavailable" -> getString(R.string.action_unavailable, code)
                    "voice_request_limit" -> getString(R.string.voice_request_limit)
                    else -> getString(receiverErrorResource(code), code)
                }
                cancelOwnedInput(status)
                if (code in taskViewErrors && foreground) {
                    Toast.makeText(this, status, Toast.LENGTH_LONG).show()
                }
            }
        }
    }
    private fun finishVoice(released: Boolean, atNanos: Long = System.nanoTime()) {
        synchronized(voiceLock) {
            val request = voiceRequest ?: return
            when (if (released) VoiceHoldPolicy.onNormalRelease(voice, endNormally)
                  else VoiceHoldPolicy.onCancelRequest(voice, endNormally)) {
                VoiceHoldReleaseAction.IGNORE -> return
                VoiceHoldReleaseAction.MARK_PENDING_END -> {
                    releasedAtNanos = atNanos
                    requestedAt = SystemClock.elapsedRealtime()
                }
                VoiceHoldReleaseAction.FINISH_CAPTURE -> stopLiveCapture(request, atNanos)
                VoiceHoldReleaseAction.CANCEL -> cancelVoice(request, getString(R.string.cancel_recording))
            }
        }
    }

    private fun stopLiveCapture(request: String, atNanos: Long) {
        releasedAtNanos = atNanos
        voice = VoiceState.STOPPING
        requestedAt = SystemClock.elapsedRealtime()
        if (!capture.finish(atNanos)) cancelVoice(request, getString(R.string.voice_end_failed))
    }

    private fun startVoice(): String? {
        if (!foreground || !ready || !voiceCapable) return null
        synchronized(voiceLock) {
            if (voiceRequest != null) return null
            if (capture.isBusy()) { status = getString(R.string.mic_busy); return null }
            if (client.voiceRequestLimitReached()) {
                status = getString(R.string.voice_request_limit)
                return null
            }
            val fixed = packageName == REALTIME_QA_PACKAGE && qaSourceFile.isFile
            if (!fixed && checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                permissionRequest.launch(arrayOf(Manifest.permission.RECORD_AUDIO)); return null
            }
            val next = UUID.randomUUID().toString().replace("-", "")
            voiceRequest = next; releasedAtNanos = null; requestedAt = SystemClock.elapsedRealtime()
            voice = VoiceState.WAITING
            voiceReachedLimit = false
            status = ""
            fixedQaRequest = next.takeIf { fixed }
            fixedQaTiming = if (packageName == REALTIME_QA_PACKAGE) FixedSourceTiming(filesDir) else null
            if (!client.voiceStart(next, fixedQaSource = fixed, timing = fixedQaTiming)) {
                finishFixedQaTiming("start_rejected")
                voiceRequest = null
                voice = VoiceState.IDLE
                status = getString(if (client.voiceRequestLimitReached()) R.string.voice_request_limit else R.string.voice_unsent)
                return null
            }
            if (fixed) android.util.Log.i("ButtonPointRealtimeQA", "press_ns=" + System.nanoTime())
            return next
        }
    }

    @Composable private fun MobileUi() {
        val visiblePage = page
        SkinHost({ drag || voiceRequest != null || voice != VoiceState.IDLE }) { skinSession, trackInput, skinDocuments ->
            if (service != null) RemoteTheme {
                MobileContent(visiblePage, skinSession, trackInput, skinDocuments)
            }
        }
    }

    @Composable
    private fun MobileContent(
        visiblePage: Int, skinSession: SkinSession, modifier: Modifier, skinDocuments: SkinDocuments,
    ) {
        val pageImage = skinImage("surfaces/page-bg")
        val background = MaterialTheme.colorScheme.background
        val dock = dockBackground()
        val assets = LocalSkinAssets.current
        val useProgramBars = assets != null && (assets.images.isNotEmpty() || assets.palette != null ||
            skinSession.renderedState?.themeMode != SkinThemeMode.SYSTEM)
        var barsStyled by remember { mutableStateOf(false) }
        LaunchedEffect(useProgramBars, background, dock) {
            if (useProgramBars) {
                enableEdgeToEdge(
                    statusBarStyle = if (background.luminance() < .35f)
                        SystemBarStyle.dark(background.toArgb()) else SystemBarStyle.light(background.toArgb(), background.toArgb()),
                    navigationBarStyle = if (dock.luminance() < .35f)
                        SystemBarStyle.dark(dock.toArgb()) else SystemBarStyle.light(dock.toArgb(), dock.toArgb()),
                )
                barsStyled = true
            } else if (barsStyled) {
                enableEdgeToEdge(navigationBarStyle = SystemBarStyle.dark(0xFF161616.toInt()))
                barsStyled = false
            }
        }
        MobilePages(visiblePage, skinSession, modifier, pageImage, skinDocuments)
    }

    private fun updateVoiceTimer(now: Long, cutoffNanos: Long) {
        if (voice == VoiceState.RECORDING) {
            elapsed = ((now - startedAt) / 1000).toInt()
            if (now - requestedAt >= 59_000) {
                voiceReachedLimit = true
                status = getString(R.string.voice_limit)
                finishVoice(released = true, atNanos = cutoffNanos)
            }
        } else if (voiceRequest != null && voice != VoiceState.CANCELING) {
            val timeout = if (voice == VoiceState.FINISHING) BluetoothClient.VOICE_FINISH_TIMEOUT_MS else 10_000L
            if (now - requestedAt > timeout) cancelOwnedInput(getString(R.string.voice_timeout))
        }
    }

    @Composable
    private fun MobilePages(
        visiblePage: Int, skinSession: SkinSession, modifier: Modifier, pageImage: SkinImage?, skinDocuments: SkinDocuments,
    ) {
        val libraryScroll = rememberScrollState()
        val deviceScroll = rememberScrollState()
        LaunchedEffect(Unit) {
            while (true) {
                delay(250)
                updateVoiceTimer(SystemClock.elapsedRealtime(), System.nanoTime())
            }
        }
        BoxWithConstraints(
            modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal))
        ) {
            val compact = maxHeight < 500.dp
            val split = compact && maxWidth > maxHeight && maxWidth >= 480.dp
            val pointerPage = visiblePage == 0 || visiblePage == 1
            val workspace: @Composable (Modifier) -> Unit = { area ->
                Box(area.skinBackground(pageImage), contentAlignment = Alignment.TopCenter) {
                    BoxWithConstraints(Modifier.widthIn(max = 480.dp).fillMaxSize()) {
                        val margin = if (maxWidth < 340.dp) 12.dp else 16.dp
                        val content = Modifier.fillMaxSize().padding(horizontal = margin)
                        when (visiblePage) {
                            0, 1 -> key(visiblePage) {
                                RemotePointerLayout(
                                    viewportHeight = maxHeight,
                                    minimumSurface = if (visiblePage == 0 || compact) 176.dp else 216.dp,
                                    horizontalPadding = margin,
                                    surfaceFirst = split,
                                    modifier = Modifier.fillMaxSize(),
                                    shortcuts = if (visiblePage == 0) { { HomeShortcuts(split) } } else null,
                                    surface = { controlArea ->
                                        if (visiblePage == 0) {
                                            DirectionPad(ready, client, { sendKey(it) }, controlArea)
                                        } else {
                                            Touchpad(controlArea)
                                        }
                                    },
                                )
                            }
                            2 -> Column(
                                content.verticalScroll(libraryScroll).padding(vertical = 12.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                listOf(
                                    "pointer" to getString(R.string.mouse),
                                    "navigation" to getString(R.string.navigation),
                                    "editing" to getString(R.string.editing),
                                    "media" to getString(R.string.media),
                                ).forEach { (group, title) ->
                                    val groupImage = skinImage("surfaces/library-group")
                                    Column(
                                        Modifier.fillMaxWidth().skinBackground(groupImage),
                                        verticalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        LibraryGroupHeader(title, groupImage != null || pageImage != null)
                                        ActionGrid(actions.filter { it.group == group })
                                    }
                                }
                                if (dragCapable) SkinOutlinedButton(onClick = {
                                    val next = !drag
                                    if (client.drag(next)) {
                                        drag = next
                                        feedback()
                                    } else status = getString(R.string.drag_failed)
                                }, enabled = ready) { Text(if (drag) getString(R.string.release_drag) else getString(R.string.hold_drag)) }
                            }
                            else -> Column(
                                content.verticalScroll(deviceScroll).then(
                                    if (pageImage == null) Modifier else Modifier.background(MaterialTheme.colorScheme.background)
                                ).padding(vertical = 12.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) { DevicesPage(skinSession, skinDocuments) }
                        }
                    }
                }
            }
            if (split) {
                // Stacked bars can consume the entire height at large font scales.
                // Reserve room for the pointer even when a connection notice wraps.
                val panelWidth = (maxWidth / 2).coerceAtLeast(320.dp).coerceAtMost(maxWidth - 240.dp)
                Row(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)
                    .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Vertical))) {
                    Column(Modifier.width(panelWidth).fillMaxHeight()) {
                        Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
                            ConnectionHeader(compact = false, sidePanel = true)
                        }
                        RemoteNavigation(visiblePage, ::selectPage)
                        GlobalControls(compact, visiblePage, narrowPanel = panelWidth < 300.dp)
                    }
                    Column(Modifier.weight(1f).fillMaxHeight()) {
                        workspace(Modifier.weight(1f).fillMaxWidth())
                        if (pointerPage) PointerKeys(sidePanel = true)
                    }
                }
            } else {
                Scaffold(
                    topBar = {
                        Column {
                            ConnectionHeader(compact)
                            RemoteNavigation(visiblePage, ::selectPage)
                        }
                    },
                    bottomBar = {
                        Column {
                            if (pointerPage) PointerKeys()
                            GlobalControls(compact, visiblePage)
                        }
                    },
                    contentWindowInsets = WindowInsets(0, 0, 0, 0),
                ) { padding -> workspace(Modifier.fillMaxSize().padding(padding)) }
            }
            IncomingControlConfirmation(
                Modifier.align(Alignment.TopCenter)
                    .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Vertical))
                    .padding(12.dp)
                    .widthIn(max = 480.dp)
                    .fillMaxWidth(),
            )
        }
        savedComputer(pendingRemoval)?.let { removed ->
            SkinDialog(onDismissRequest = { pendingRemoval = null }, title = { Text(getString(R.string.remove_title)) },
                text = { Text(getString(R.string.remove_body, removed.alias)) },
                confirmButton = { SkinTextButton(onClick = {
                    pendingRemoval = null
                    retireSavedComputer(removed.address, getString(R.string.removed))
                    persistComputers(ComputerStore.remove(computers, removed.address))
                    if (viewedAddress == removed.address) viewComputer(null)
                }) { Text(getString(R.string.remove)) } },
                dismissButton = { SkinTextButton(onClick = { pendingRemoval = null }) { Text(getString(R.string.cancel)) } })
        }
        mappingRoute?.let { route ->
            val currentProfile = service?.profileForRoute(route) ?: RemoteProfile()
            val routeAvailable = route in mappingRoutes.values
            val alias = savedComputer(route.address)?.alias.orEmpty()
            var draft by remember(route, currentProfile.revision) { mutableStateOf(currentProfile.bindings) }
            var editing by remember(route) { mutableStateOf<String?>(null) }
            SkinDialog(onDismissRequest = { mappingRoute = null }, title = { Text(getString(R.string.mapping_title, alias)) }, text = {
                Column(Modifier.heightIn(max = 440.dp).verticalScroll(rememberScrollState())) {
                    Text(getString(if (routeAvailable) R.string.mapping_help else R.string.mapping_connection_changed))
                    actions.forEach { action ->
                        SkinTextButton(enabled = routeAvailable && currentProfile.revision >= 0 &&
                            !action.id.startsWith("pointer.move.") && !action.id.startsWith("keyboard.arrow."), onClick = { editing = action.id }) { Text("${action.label} → ${actions.find { it.id == (draft[action.id] ?: action.id) }?.label ?: action.label}") }
                    }
                    SkinTextButton(enabled = routeAvailable && currentProfile.revision >= 0,
                        onClick = { draft = actions.associate { it.id to it.id } }) { Text(getString(R.string.reset_mapping)) }
                }
            }, confirmButton = { SkinTextButton(enabled = routeAvailable && currentProfile.revision >= 0, onClick = {
                if (service?.saveProfile(route, currentProfile.revision, JSONObject(draft)) == true) {
                    pendingMapping = route
                    status = getString(R.string.await_mapping)
                    mappingRoute = null
                }
            }) { Text(getString(R.string.save)) } }, dismissButton = { SkinTextButton(onClick = { mappingRoute = null }) { Text(getString(R.string.cancel)) } })
            editing?.takeIf { routeAvailable && currentProfile.revision >= 0 }?.let { id ->
                SkinDialog(onDismissRequest = { editing = null }, title = { Text(getString(R.string.select_action)) }, text = {
                    Column(Modifier.heightIn(max = 400.dp).verticalScroll(rememberScrollState())) {
                        actions.forEach { target -> SkinTextButton(onClick = { draft = draft + (id to target.id); editing = null }) { Text(target.label) } }
                    }
                }, confirmButton = { SkinTextButton(onClick = { editing = null }) { Text(getString(R.string.cancel)) } })
            }
        }
        pairingAddress?.let { replace ->
            SkinDialog(onDismissRequest = { pairingAddress = null }, title = { Text(getString(R.string.select_computer)) }, text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    if (bonded.isEmpty()) Text(getString(R.string.no_devices))
                    bonded.forEach { device ->
                        SkinTextButton(onClick = { saveTarget(device, replace) }) {
                            Text("${safeDeviceName(device)}\n${device.address.takeLast(5)}")
                        }
                    }
                }
            }, confirmButton = { SkinTextButton(onClick = { pairingAddress = null }) { Text(getString(R.string.close)) } })
        }
    }

    @OptIn(ExperimentalLayoutApi::class)
    @Composable
    private fun IncomingControlConfirmation(modifier: Modifier) {
        val connected = service ?: return
        val offer = connected.incomingControlOffer ?: return
        val presentation = connected.incomingPresentation
        val previous = offer.previous?.let { connected.controlComputerName(it.computerId) }.orEmpty()
        val keepControl: () -> Unit = { connected.respondToControlOffer(offer, presentation, accept = false) }

        // A dialog window would take input focus from the controller before a decision.
        key(offer, presentation) {
            BackHandler(onBack = keepControl)
            Surface(
                modifier = modifier.semantics { liveRegion = LiveRegionMode.Polite },
                shape = AlertDialogDefaults.shape,
                color = AlertDialogDefaults.containerColor,
                shadowElevation = 6.dp,
            ) {
                Column(
                    Modifier.verticalScroll(rememberScrollState()).padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(stringResource(R.string.control_offer_title), style = MaterialTheme.typography.titleLarge)
                    Text(stringResource(R.string.control_offer_busy_body, connected.controlComputerName(offer.computerId), previous))
                    if (voiceRequest != null) Text(stringResource(R.string.control_offer_active_recording))
                    FlowRow(
                        Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
                    ) {
                        SkinTextButton(onClick = keepControl) { Text(stringResource(R.string.control_offer_keep)) }
                        SkinTextButton(onClick = {
                            if (connected.respondToControlOffer(offer, presentation, accept = true)) {
                                val handoff = connected.coordinator.snapshot()
                                if (handoff.requestId == offer.requestId && handoff.phase in setOf(
                                        ControlCoordinator.Phase.PROCEEDING, ControlCoordinator.Phase.COMMITTING,
                                        ControlCoordinator.Phase.COMMITTED,
                                    )) cancelOwnedInput(getString(R.string.control_committing))
                            }
                        }) { Text(stringResource(R.string.control_offer_accept)) }
                    }
                }
            }
        }
    }

    @Composable
    private fun LibraryGroupHeader(title: String, onArtwork: Boolean) {
        val divider = skinImage("surfaces/library-divider")
        Row(
            Modifier.fillMaxWidth().padding(top = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                title,
                Modifier.readable(onArtwork, MaterialTheme.colorScheme.surface),
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (divider == null) HorizontalDivider(Modifier.weight(1f))
            else SkinLayer(divider, Modifier.weight(1f).height(1.dp))
        }
    }

    private fun feedback(allowSound: Boolean = true) {
        if (keyHaptics) keyFeedback.vibrate(strength)
        if (allowSound && keySounds && voiceRequest == null) keyFeedback.playClick(soundLevel)
    }

    private fun sendKey(id: String, requireLiteral: Boolean = false) {
        if (!foreground || !ready) return
        val connected = service ?: return
        val active = connected.coordinator.snapshot().active
        if (active != controlView?.active) return
        val profile = connected.profileFor(active)
        val mapped = profile.bindings[id] ?: id
        if (requireLiteral && !profile.permitsLiteral(id)) {
            status = if (profile.revision < 0) getString(R.string.sync_first)
                else getString(R.string.literal_mapped, actions.find { it.id == mapped }?.label ?: mapped)
            return
        }
        if (client.sendAction(id, requireLiteral)) feedback() else status = getString(R.string.key_unsent)
    }

    private fun selectPage(index: Int) {
        if (page == index) return
        val active = voiceRequest != null || drag
        cancelOwnedInput(if (active) getString(R.string.page_changed) else status)
        page = index
    }

    @Composable
    private fun HomeShortcuts(sidePanel: Boolean) {
        BoxWithConstraints(Modifier.fillMaxWidth()) {
            val switchApp = stringResource(R.string.action_window_switch_app)
            val useIcons = sidePanel && maxWidth < 380.dp && LocalDensity.current.fontScale >= 1.3f
            val wrapSwitchApp = maxWidth < 400.dp && LocalDensity.current.fontScale >= 1.8f
            Row(
                Modifier.fillMaxWidth().height(IntrinsicSize.Min),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                RemoteShortcut(
                    switchApp, RemoteIcon.SwitchApp, ready,
                    { sendKey("window.switch_app", requireLiteral = true) }, Modifier.weight(1f).fillMaxHeight(),
                    displayLabel = if (wrapSwitchApp) stringResource(R.string.shortcut_switch_app_multiline) else switchApp,
                    iconOnly = useIcons,
                )
                RemoteShortcut(
                    stringResource(R.string.action_keyboard_escape), null, ready,
                    { sendKey("keyboard.escape", requireLiteral = true) }, Modifier.weight(1f).fillMaxHeight(),
                )
                RemoteShortcut(
                    stringResource(R.string.shortcut_backspace), RemoteIcon.Backspace, ready,
                    { sendKey("keyboard.backspace", requireLiteral = true) }, Modifier.weight(1f).fillMaxHeight(),
                    iconOnly = useIcons,
                )
            }
        }
    }

    @Composable
    private fun PointerKeys(sidePanel: Boolean = false) {
        Box(Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.background), contentAlignment = Alignment.Center) {
            BoxWithConstraints(Modifier.widthIn(max = 480.dp).fillMaxWidth()) {
                val margin = if (maxWidth < 340.dp) 12.dp else 16.dp
                val smallKeys = sidePanel && maxWidth < 380.dp && LocalDensity.current.fontScale >= 1.3f
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = margin)
                        .padding(bottom = if (sidePanel) 6.dp else 10.dp)
                        .then(if (sidePanel) Modifier.height(IntrinsicSize.Min) else Modifier),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    listOf(
                        "pointer.click.left" to R.string.left_click,
                        "pointer.click.right" to R.string.right_click,
                        "keyboard.enter" to R.string.enter,
                    ).forEach { (id, label) ->
                        RemoteKey(
                            stringResource(label), ready, { sendKey(id, requireLiteral = true) },
                            Modifier.weight(1f).then(if (sidePanel) Modifier.fillMaxHeight() else Modifier),
                            smallLabel = smallKeys,
                        )
                    }
                }
            }
        }
    }

    private fun connectionNotice(): String {
        val retry = retryNotice.resource
        return when {
            voiceReachedLimit && (voice == VoiceState.STOPPING || voice == VoiceState.FINISHING) -> getString(R.string.voice_limit)
            voiceRequest != null -> getString(if (voice == VoiceState.RECORDING) R.string.recording else voice.label)
            status.isNotBlank() -> status
            retry != null -> getString(retry)
            deniedPermission == Manifest.permission.RECORD_AUDIO && ready && voiceCapable -> getString(R.string.mic_permission_denied)
            deniedPermission == Manifest.permission.BLUETOOTH_CONNECT -> getString(R.string.permission_denied)
            else -> ""
        }
    }

    @Composable
    private fun ConnectionHeader(compact: Boolean, sidePanel: Boolean = false) {
        val palette = MaterialTheme.colorScheme
        val largeText = LocalDensity.current.fontScale >= 1.5f
        val connecting = connectionPhase == ConnectionPhase.CONNECTING
        val headerImage = skinImage("surfaces/header")
        val noticeImage = skinImage("surfaces/notice")
        val notice = connectionNotice()
        Surface(color = palette.background) {
            Column(
                Modifier.fillMaxWidth().statusBarsPadding().skinBackground(headerImage),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                BoxWithConstraints(Modifier.widthIn(max = 480.dp).fillMaxWidth()) {
                    val margin = if (maxWidth < 340.dp) 12.dp else 16.dp
                    val narrowPanel = sidePanel && maxWidth < 320.dp
                    Column(
                        Modifier.fillMaxWidth().padding(horizontal = margin, vertical = 8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Row(
                            Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(
                                Modifier.weight(1f).readable(headerImage != null, palette.background),
                                verticalArrangement = Arrangement.spacedBy(2.dp),
                            ) {
                                if (narrowPanel) ComputerListAction(short = true)
                                else Text(
                                    "ButtonPoint", style = MaterialTheme.typography.titleLarge,
                                    fontSize = if (largeText) 18.sp else 22.sp, fontWeight = FontWeight.Bold,
                                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                                )
                                if (!largeText && !narrowPanel) ConnectionLabel(connecting)
                            }
                            ConnectionAction(connecting, largeText)
                        }
                        if (largeText || narrowPanel) Box(Modifier.readable(headerImage != null, palette.background)) {
                            ConnectionLabel(connecting, showList = !narrowPanel, shortAction = sidePanel)
                        }
                        if (notice.isNotBlank()) {
                            val caption: @Composable () -> Unit = {
                                Text(
                                    notice,
                                    Modifier.readable(headerImage != null || noticeImage != null, palette.background)
                                        .semantics { liveRegion = LiveRegionMode.Polite },
                                    style = MaterialTheme.typography.bodySmall,
                                    color = if (voice == VoiceState.RECORDING) remoteConnectedColor() else palette.onSurfaceVariant,
                                    maxLines = when {
                                        sidePanel -> Int.MAX_VALUE
                                        compact -> 1
                                        else -> 2
                                    },
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            if (noticeImage == null) caption()
                            else Box(Modifier.fillMaxWidth().skinBackground(noticeImage)) { caption() }
                        }
                    }
                }
            }
        }
    }

    @Composable
    private fun ConnectionLabel(connecting: Boolean, showList: Boolean = true, shortAction: Boolean = false) {
        val palette = MaterialTheme.colorScheme
        val current = savedComputer(activeComputerId)
        val connection = when {
            ready -> stringResource(R.string.connected)
            connecting -> stringResource(R.string.connecting)
            else -> stringResource(R.string.disconnected)
        }
        val label = buildAnnotatedString {
            append(connection)
            current?.let {
                append(" · ")
                withStyle(SpanStyle(color = palette.onBackground, fontWeight = FontWeight.Medium)) {
                    append(it.alias.ifBlank { getString(R.string.bluetooth_computer) })
                    append(" · ")
                    append(it.address.takeLast(5))
                }
            }
        }
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Box(Modifier.size(13.dp), contentAlignment = Alignment.Center) {
                if (connecting && !ready) {
                    CircularProgressIndicator(Modifier.size(12.dp), color = palette.onSurfaceVariant, strokeWidth = 2.dp)
                } else {
                    val color = if (ready) remoteConnectedColor() else palette.onSurfaceVariant
                    Spacer(Modifier.size(7.dp).background(color, CircleShape))
                }
            }
            Text(
                label, Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
                color = palette.onSurfaceVariant, style = MaterialTheme.typography.bodySmall,
                maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
            if (showList) ComputerListAction(shortAction)
        }
    }

    @Composable
    private fun ComputerListAction(short: Boolean) {
        TextButton(onClick = { selectPage(3) }, modifier = Modifier.heightIn(min = 48.dp)) {
            val label = stringResource(R.string.computer_list)
            if (short) {
                Text(stringResource(R.string.nav_devices), Modifier.clearAndSetSemantics { contentDescription = label })
            } else Text(label)
        }
    }

    private fun loadComputers() {
        val legacy = buildMap {
            for (slot in 0..2) {
                put("name$slot", preferences.getString("name$slot", "").orEmpty())
                put("address$slot", preferences.getString("address$slot", "").orEmpty())
            }
            put("selected", preferences.getInt("selected", 0).toString())
            put("sendWithCtrl", preferences.getBoolean("sendWithCtrl", false).toString())
        }
        val migration = ComputerStore.migrate(legacy, preferences.getString("computers_schema2", null))
        if (migration.skipped.contains("corrupt")) return
        if (migration.wrote) {
            preferences.edit {
                putString("targets_schema1_backup", migration.backupJson)
                putString("computers_schema2", migration.computersJson)
            }
        }
        computers = migration.computers
        val savedView = preferences.getString("viewed_computer_address", null)
        viewedAddress = if (savedView != null) savedComputer(savedView)?.address else {
            val legacySelected = preferences.getInt("selected", 0)
            computers.firstOrNull { it.order == legacySelected }?.address
        }
    }

    private fun refreshControlState() {
        val connected = service
        controlView = connected?.coordinator?.snapshot()
        openingSwitch = connected?.client?.controlSwitchOpening()
        if (controlView?.active != null || openingSwitch != null || controlSwitchInProgress()) retryNotice.resource = null
        onlineComputers = if (connected == null) emptyMap() else buildMap {
            computers.forEach { row ->
                if (connected.client.controlReady(row.address)) {
                    put(row.address, connected.client.controlReceiverState(row.address) ?: "syncing")
                }
            }
        }
        mappingRoutes = if (connected == null) emptyMap() else buildMap {
            computers.forEach { row ->
                connected.profileRoute(row.address)?.let { put(row.address, it) }
            }
        }
        if (controlView?.active != null || connectionPhase != ConnectionPhase.CONNECTING) {
            ready = foreground && connected?.client?.isReady() == true
        }
        if (!ready && controlView?.active == null) {
            voiceCapable = false
            dragCapable = false
        }
    }

    private fun requestSwitch(address: String) {
        val connected = service ?: return
        val target = savedComputer(address) ?: return
        val computer = ComputerStore.computerId(target.address) ?: return
        if (!foreground || activeComputerId == computer || controlSwitchInProgress()) return
        retryNotice.resource = null
        if (legacyControlInUse()) {
            status = getString(R.string.stop_legacy_before_switch)
            return
        }
        if (openingSwitch != null && openingSwitch != computer) connected.client.cancelOpeningControlSwitch()
        val device = if (connected.client.controlReady(address)) null else {
            if (!hasBluetoothPermission()) { askBluetooth(); refreshControlState(); return }
            refreshBonded()
            val device = bonded.firstOrNull { it.address.equals(address, ignoreCase = true) }
            if (device == null || !bluetoothEnabled) {
                status = if (bluetoothEnabled) getString(R.string.choose_paired) else getString(R.string.enable_bluetooth)
                refreshControlState()
                return
            }
            device
        }
        if (connected.requestControl(SavedTarget(target.alias, target.address), device)) {
            status = ""
            requestNotificationPermissionIfNeeded()
        } else {
            status = getString(R.string.control_connect_failed)
        }
        refreshControlState()
    }

    private fun controlSwitchInProgress(): Boolean = when (controlView?.phase) {
        ControlCoordinator.Phase.AWAITING, ControlCoordinator.Phase.PROCEEDING, ControlCoordinator.Phase.COMMITTING -> true
        else -> false
    }

    private fun legacyControlInUse(): Boolean = controlView?.active == null && service?.target != null

    private fun profileReplyRoute(message: JSONObject): ProfileRoute? {
        val computer = message.optString("computerId")
        if (computer.isNotEmpty() && message.has("connectionGeneration")) {
            return ProfileRoute.Control(computer, message.optInt("connectionGeneration"))
        }
        val legacy = service?.target ?: return null
        val address = ComputerStore.computerId(legacy.saved.address) ?: return null
        return ProfileRoute.Legacy(address, legacy.token)
    }

    private var stopQaRunning by mutableStateOf(false)

    private fun startStopQa() {
        if (!BuildConfig.AXON_STOP_QA || stopQaRunning) return
        val source = service?.client ?: return
        val token = source.beginTouchpadGesture() ?: return
        val tag = "ButtonPointStopQa"
        val run = SystemClock.elapsedRealtimeNanos()
        stopQaRunning = true
        android.util.Log.i(tag, "source_begin run=$run")
        val handler = android.os.Handler(android.os.Looper.getMainLooper())
        var step = 0
        val task = object : Runnable {
            override fun run() {
                if (step >= 220 || isDestroyed) {
                    source.endTouchpadGesture(token, canceled = true)
                    stopQaRunning = false
                    android.util.Log.i(tag, "source_end run=$run attempts=$step")
                    return
                }
                val delta = if (step % 24 < 12) 5 else -5
                val accepted = source.move(delta, 0, token)
                android.util.Log.i(tag, "attempt run=$run step=$step accepted=$accepted ns=${SystemClock.elapsedRealtimeNanos()}")
                step++
                handler.postDelayed(this, 16)
            }
        }
        handler.post(task)
    }

    @Composable
    private fun ConnectionAction(connecting: Boolean, largeText: Boolean) {
        val palette = MaterialTheme.colorScheme
        val action = Modifier.widthIn(min = 88.dp, max = 144.dp).heightIn(min = 48.dp)
        val shape = RoundedCornerShape(12.dp)
        if (BuildConfig.AXON_STOP_QA && ready) {
            TextButton(onClick = ::startStopQa, enabled = !stopQaRunning) { Text("QA Run") }
        }
        if (ready || connecting) {
            SkinFilledButton(
                onClick = {
                    if (BuildConfig.AXON_STOP_QA) {
                        android.util.Log.i("ButtonPointStopQa", "stop_enter ns=${SystemClock.elapsedRealtimeNanos()}")
                    }
                    cancelOwnedInput(getString(R.string.stopped))
                    service?.disconnect()
                    ready = false
                    if (BuildConfig.AXON_STOP_QA) {
                        android.util.Log.i("ButtonPointStopQa", "stop_complete ns=${SystemClock.elapsedRealtimeNanos()}")
                    }
                },
                modifier = action,
                fill = EmergencyStop,
                ink = Color.White,
                slot = "dock/stop",
                shape = shape,
                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
            ) {
                if (!largeText) {
                    RemoteGlyph(RemoteIcon.Stop, Color.White, 15.dp)
                    Spacer(Modifier.width(4.dp))
                }
                Text(stringResource(R.string.stop), fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
            }
        } else {
            SkinOutlinedButton(
                onClick = {
                    val target = savedComputer(viewedAddress) ?: computers.singleOrNull()
                    if (target == null) selectPage(3) else requestSwitch(target.address)
                },
                modifier = action,
                border = BorderStroke(1.dp, palette.outline),
                ink = palette.onBackground,
                fill = palette.background,
                slot = "dock/connect",
                shape = shape,
                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
            ) { Text(stringResource(R.string.connect), textAlign = TextAlign.Center) }
        }
    }

    @Composable
    private fun GlobalControls(compact: Boolean, visiblePage: Int, narrowPanel: Boolean = false) {
        val largeText = LocalDensity.current.fontScale >= 1.5f
        val tight = narrowPanel && largeText
        val canSpeak = ready && voiceCapable
        val recording = voice == VoiceState.RECORDING
        val label = when {
            ready && !voiceCapable -> getString(R.string.voice_disabled)
            voiceRequest == null -> getString(R.string.hold_to_talk)
            voice == VoiceState.CANCELING -> getString(R.string.voice_canceling)
            endNormally -> getString(R.string.finishing)
            recording -> getString(R.string.release_voice, elapsed)
            else -> getString(R.string.preparing)
        }
        RemoteDock {
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                val voiceHeight = if (compact) 50.dp else 56.dp
                val voiceFill = if (canSpeak) dockInk() else dockBackground()
                val preferredInk = if (canSpeak) dockBackground() else dockMuted()
                val voiceInk = if (LocalSkinAssets.current?.palette != null) {
                    readableInk(preferredInk, voiceFill, MaterialTheme.colorScheme.onSurface)
                } else preferredInk
                val voiceImage = skinStateImage("dock/voice", when {
                    !canSpeak -> "disabled"
                    voiceRequest != null -> "active"
                    else -> "normal"
                })
                Surface(
                    shape = RoundedCornerShape(16.dp),
                    color = voiceFill,
                    contentColor = voiceInk,
                    border = if (canSpeak) null else BorderStroke(1.dp, dockOutline()),
                    modifier = Modifier.weight(2f).heightIn(min = voiceHeight).semantics(mergeDescendants = true) {
                        role = Role.Button
                        if (!canSpeak) disabled() else onClick(label = getString(R.string.dictate_action)) {
                            if (voiceRequest == null) startVoice() else finishVoice(released = true)
                            true
                        }
                    }.pointerInput(canSpeak, visiblePage, activeComputerId) {
                        if (canSpeak) awaitEachGesture {
                            val down = awaitFirstDown()
                            down.consume()
                            if (endNormally && voiceRequest != null) {
                                return@awaitEachGesture
                            }
                            val request = startVoice() ?: return@awaitEachGesture
                            var releasedAt: Long? = null
                            try {
                                while (true) {
                                    val touch = awaitPointerEvent().changes.find { it.id == down.id } ?: break
                                    if (touch.isConsumed || touch.position.x < 0 || touch.position.y < 0 ||
                                        touch.position.x >= size.width || touch.position.y >= size.height) break
                                    if (!touch.pressed) { releasedAt = System.nanoTime(); touch.consume(); break }
                                    touch.consume()
                                }
                            } finally {
                                if (request == voiceRequest) {
                                    val at = releasedAt
                                    if (at == null) finishVoice(released = false) else finishVoice(released = true, atNanos = at)
                                }
                            }
                        }
                    },
                ) {
                    Row(
                        Modifier.skinBackground(voiceImage).padding(horizontal = 6.dp, vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(7.dp, Alignment.CenterHorizontally),
                    ) {
                        if (!largeText) Box(Modifier.readable(voiceImage != null, voiceFill)) {
                            RemoteGlyph(RemoteIcon.Mic, voiceInk, 19.dp, voiceFill)
                        }
                        Text(
                            label, Modifier.readable(voiceImage != null, voiceFill),
                            fontSize = if (tight) 11.sp else 18.sp, fontWeight = FontWeight.SemiBold,
                            textAlign = TextAlign.Center,
                            style = if (tight) MaterialTheme.typography.labelSmall else MaterialTheme.typography.titleMedium,
                        )
                    }
                }
                val canSend = ready && voiceRequest == null && voice == VoiceState.IDLE
                val sendInk = if (canSend) dockInk() else dockMuted()
                SkinOutlinedButton(
                    onClick = {
                        if (voiceRequest == null && voice == VoiceState.IDLE) {
                            sendKey(if (savedComputer(activeComputerId)?.sendWithCtrl == true) "keyboard.ctrl_enter" else "keyboard.enter", requireLiteral = true)
                        }
                    },
                    enabled = canSend,
                    modifier = Modifier.weight(1f).heightIn(min = voiceHeight),
                    border = BorderStroke(1.dp, dockOutline()),
                    ink = dockInk(),
                    disabledInk = dockMuted(),
                    fill = dockBackground(),
                    slot = "dock/send",
                    shape = RoundedCornerShape(12.dp),
                    contentPadding = PaddingValues(4.dp),
                ) {
                    if (!largeText) {
                        RemoteGlyph(RemoteIcon.Send, sendInk, 15.dp, dockBackground())
                        Spacer(Modifier.width(5.dp))
                    }
                    Text(getString(R.string.send), fontSize = if (tight) 12.sp else 16.sp, textAlign = TextAlign.Center)
                }
            }
        }
    }

    @Composable
    private fun ActionGrid(items: List<Action>) {
        val columns = if (LocalDensity.current.fontScale >= 1.5f) 1 else 2
        val indexed = remember(actions) { actions.associateBy { it.id } }
        val bindings = service?.profileFor(controlView?.active)?.bindings.orEmpty()
        items.chunked(columns).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                row.forEach { action ->
                    val effective = indexed[bindings[action.id]] ?: action
                    val shortcut = if (effective != action) getString(R.string.original_key, action.label) else when (action.id) {
                        "keyboard.arrow.up" -> "↑"
                        "keyboard.arrow.down" -> "↓"
                        "keyboard.arrow.left" -> "←"
                        "keyboard.arrow.right" -> "→"
                        "keyboard.copy" -> "Ctrl+C"
                        "keyboard.paste" -> "Ctrl+V"
                        else -> null
                    }
                    RemoteKey(
                        effective.label, ready, { sendKey(action.id) }, Modifier.weight(1f),
                        minimumHeight = 72.dp, shortcut = shortcut,
                    )
                }
                if (row.size < columns) Spacer(Modifier.weight(1f))
            }
        }
    }

    @OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)
    @Composable
    private fun Touchpad(modifier: Modifier) {
        val palette = MaterialTheme.colorScheme
        var hasMoved by remember(ready, activeComputerId) { mutableStateOf(false) }
        val shape = RoundedCornerShape(14.dp)
        val artwork = skinImage("touchpad/surface")
        Box(
            modifier.background(palette.surface, shape)
                .skinBackground(artwork, shape)
                .border(1.dp, palette.outlineVariant, shape)
                .semantics {
                    contentDescription = getString(R.string.pad_description)
                    if (!ready) disabled()
                }
                .pointerInput(ready, activeComputerId, page) {
                    if (!ready) return@pointerInput
                    awaitEachGesture {
                        val first = awaitFirstDown()
                        first.consume()
                        val touchToken = client.beginTouchpadGesture() ?: return@awaitEachGesture
                        val motion = MotionAccumulator(BuildConfig.AXON_POINTER_CANDIDATE)
                        var singleContact = if (BuildConfig.AXON_POINTER_CANDIDATE) {
                            TouchpadSampleCursor(first.uptimeMillis, first.position.x, first.position.y)
                        } else null
                        fun emitMotion(dx: Float, dy: Float, count: Int, contactsChanged: Boolean = false) {
                            val (x, y) = motion.step(dx, dy, count, contactsChanged)
                            if (BuildConfig.DEBUG && BuildConfig.AXON_POINTER_CANDIDATE &&
                                android.util.Log.isLoggable("ButtonPointW2", android.util.Log.DEBUG)) {
                                android.util.Log.d("ButtonPointW2", "raw token=$touchToken dx=$dx dy=$dy x=$x y=$y fingers=$count")
                            }
                            if (x == 0 && y == 0) return
                            hasMoved = true
                            if (count >= 2) client.scroll(x, y, touchToken) else client.move(x, y, touchToken)
                        }
                        var completed = false
                        try {
                            do {
                                val event = awaitPointerEvent()
                                val held = event.changes.filter { it.pressed && it.previousPressed }
                                val count = event.changes.count { it.pressed }
                                val contactsChanged = event.changes.any { it.pressed != it.previousPressed }
                                val sampleCursor = singleContact
                                val single = if (sampleCursor != null) {
                                    if (count == 0) event.changes.singleOrNull { it.previousPressed }
                                    else held.singleOrNull()?.takeIf { count == 1 && !contactsChanged }
                                } else null
                                if (single != null && !single.isConsumed) {
                                    for (change in single.historical) {
                                        if (change.uptimeMillis >= single.uptimeMillis) continue
                                        sampleCursor?.accept(change.uptimeMillis, change.position.x, change.position.y, historical = true)
                                            ?.let { (dx, dy) -> emitMotion(dx, dy, 1) }
                                    }
                                    sampleCursor?.accept(single.uptimeMillis, single.position.x, single.position.y)
                                        ?.let { (dx, dy) -> emitMotion(dx, dy, 1) }
                                } else if (held.isNotEmpty()) {
                                    if (contactsChanged) client.endTouchpadGesture(touchToken, segmentOnly = true)
                                    if (single == null) {
                                        val dx = held.sumOf { (it.position.x - it.previousPosition.x).toDouble() }.toFloat() / held.size
                                        val dy = held.sumOf { (it.position.y - it.previousPosition.y).toDouble() }.toFloat() / held.size
                                        emitMotion(dx, dy, count, contactsChanged)
                                    }
                                }
                                if (BuildConfig.AXON_POINTER_CANDIDATE && contactsChanged) {
                                    val remaining = event.changes.singleOrNull { it.pressed }
                                    singleContact = remaining?.let {
                                        TouchpadSampleCursor(it.uptimeMillis, it.position.x, it.position.y)
                                    }
                                }
                                event.changes.forEach { it.consume() }
                            } while (event.changes.any { it.pressed })
                            completed = true
                        } finally {
                            client.endTouchpadGesture(touchToken, canceled = !completed)
                        }
                    }
                }.padding(12.dp),
            contentAlignment = Alignment.Center,
        ) {
            if (!hasMoved) Text(
                if (ready) getString(R.string.move_hint) else getString(R.string.connect_pad),
                Modifier.readable(artwork != null, palette.surface),
                color = palette.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium,
                textAlign = TextAlign.Center,
            )
        }
    }

    @Composable
    private fun DevicesPage(skinSession: SkinSession, skinDocuments: SkinDocuments) {
        val skinState = LocalSkinState.current
        val palette = MaterialTheme.colorScheme
        var expanded by remember { mutableStateOf<String?>(null) }
        LanguageSettings(this)
        if ((connectionPhase != ConnectionPhase.DISCONNECTED || service?.hasControlForeground() == true) && !notificationsVisible) {
            Text(getString(R.string.session_notifications_hidden))
            SkinOutlinedButton(
                onClick = {
                    startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
                },
                modifier = Modifier.heightIn(min = 48.dp),
            ) { Text(getString(R.string.notification_settings)) }
        }
        ControlRequestStatus()
        computers.sortedWith(compareByDescending<ComputerStore.Computer> {
            ComputerStore.computerId(it.address) == activeComputerId
        }.thenBy { it.order }).forEach { computer ->
            key(computer.address) {
                ComputerCard(computer, expanded == computer.address) {
                    val opening = expanded != computer.address
                    expanded = if (opening) computer.address else null
                    if (opening) viewComputer(computer.address)
                }
            }
        }
        SkinOutlinedButton(
            onClick = { choosePairedComputer() },
            modifier = Modifier.heightIn(min = 48.dp),
            enabled = computers.size < ComputerStore.CAPACITY,
        ) { Text(stringResource(R.string.add_computer)) }
        if (computers.size >= ComputerStore.CAPACITY) {
            Text(stringResource(R.string.computer_capacity, ComputerStore.CAPACITY))
        }
        SkinOutlinedButton(
            onClick = { skinSession.settingsExpanded = !skinSession.settingsExpanded },
            modifier = Modifier.heightIn(min = 48.dp).semantics { selected = skinSession.settingsExpanded },
        ) { Text(stringResource(R.string.skin_heading)) }
        if (skinSession.settingsExpanded) AppearanceSettings(skinSession, skinState, skinDocuments)
        else {
            RestoreAppearance(skinSession)
            SkinNotice(skinSession, skinState)
        }
        Text(getString(R.string.connection_feedback), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        Text(
            getString(R.string.connection_help),
            style = MaterialTheme.typography.bodyMedium, color = palette.onSurfaceVariant,
        )
        SkinOutlinedButton(onClick = { startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS)) }) { Text(getString(R.string.system_pairing)) }
        SkinOutlinedButton(onClick = {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, "package:$packageName".toUri()))
        }) { Text(getString(R.string.app_permissions)) }
        FeedbackOptions()
    }

    @Composable
    private fun ControlRequestStatus() {
        if (service?.incomingControlOffer != null) return
        val opening = savedComputer(openingSwitch)
        val snapshot = controlView
        val target = savedComputer(snapshot?.targetComputerId)
        val error = controlSwitchErrorResource(snapshot)
        val message = when {
            opening != null -> stringResource(R.string.control_connecting_to, opening.alias)
            snapshot == null || snapshot.phase == ControlCoordinator.Phase.IDLE -> null
            error != null -> stringResource(error)
            snapshot.phase == ControlCoordinator.Phase.COMMITTING -> stringResource(R.string.control_committing)
            snapshot.phase == ControlCoordinator.Phase.AWAITING && target != null && snapshot.deadlineAt != null -> {
                val deadline = snapshot.deadlineAt
                var seconds by remember(deadline) { mutableLongStateOf(0L) }
                LaunchedEffect(deadline) {
                    do {
                        seconds = ((deadline - SystemClock.elapsedRealtime() + 999L) / 1_000L).coerceAtLeast(0L)
                        if (seconds > 0) delay(250L)
                    } while (seconds > 0)
                }
                stringResource(R.string.control_waiting_for, target.alias, seconds)
            }
            else -> {
                val active = snapshot.active?.let { grant ->
                    val name = savedComputer(grant.computerId)?.let { "${it.alias} · ${it.address.takeLast(5)}" }
                    grant.copy(computerId = name ?: grant.computerId.takeLast(4))
                }
                ControlEntry.headline(snapshot.copy(active = active), resources.configuration.locales[0].language)
            }
        }
        if (message != null) {
            Text(message, Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            if (opening != null || snapshot?.phase == ControlCoordinator.Phase.AWAITING) {
                SkinTextButton(
                    onClick = {
                        if (service?.client?.cancelControlRequest() == true) status = getString(R.string.control_request_cancelled)
                        refreshControlState()
                    },
                    modifier = Modifier.heightIn(min = 48.dp),
                ) { Text(stringResource(R.string.cancel_control_request)) }
            }
        }
    }

    @Composable
    private fun ComputerCard(computer: ComputerStore.Computer, expanded: Boolean, toggleManage: () -> Unit) {
        val palette = MaterialTheme.colorScheme
        val address = computer.address
        val current = ComputerStore.computerId(address) == activeComputerId
        val link = onlineComputers[address]
        val state = when {
            current -> stringResource(R.string.current_control)
            link == "busy" -> stringResource(R.string.online_busy)
            link == "syncing" -> stringResource(R.string.online_syncing)
            link != null -> stringResource(R.string.online_standby)
            else -> stringResource(R.string.saved_offline)
        }
        val alias = computer.alias.ifBlank { stringResource(R.string.bluetooth_computer) }
        val card = skinStateImage("surfaces/device-card", if (current) "selected" else "normal")
        Surface(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(14.dp),
            color = palette.surface,
            border = if (current) BorderStroke(1.5.dp, palette.onSurface) else BorderStroke(1.dp, palette.outlineVariant),
        ) {
            Column(Modifier.skinBackground(card).padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (current && LocalDensity.current.fontScale < 1.5f) {
                        Surface(
                            modifier = Modifier.size(36.dp), color = palette.onSurface, shape = RoundedCornerShape(8.dp),
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                RemoteGlyph(RemoteIcon.Computer, palette.surface, fill = palette.onSurface)
                            }
                        }
                    }
                    Column(
                        Modifier.weight(1f).readable(card != null, palette.surface),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
                    ) {
                        Text(alias, fontSize = if (current) 22.sp else 16.sp, fontWeight = FontWeight.SemiBold)
                        Text(
                            "${address.takeLast(5)} · $state",
                            color = if (current) remoteConnectedColor(palette.surface) else palette.onSurfaceVariant,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
                if (!current) {
                    SkinOutlinedButton(
                        onClick = { requestSwitch(address) },
                        enabled = !controlSwitchInProgress() && !legacyControlInUse(),
                        modifier = Modifier.heightIn(min = 48.dp),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Text(when {
                            link == "busy" -> stringResource(R.string.request_control_switch)
                            voiceRequest != null && link == "idle" -> stringResource(R.string.end_recording_and_switch)
                            else -> stringResource(R.string.switch_control)
                        })
                    }
                    if (legacyControlInUse()) Text(stringResource(R.string.stop_legacy_before_switch))
                }
                SkinTextButton(onClick = toggleManage, modifier = Modifier.heightIn(min = 48.dp)) {
                    Text(if (expanded) stringResource(R.string.collapse) else stringResource(R.string.manage))
                }
                if (expanded) {
                    Text(stringResource(R.string.settings_for_computer, alias), style = MaterialTheme.typography.titleSmall)
                    SkinField(
                        value = computer.alias,
                        onValueChange = { name ->
                            val label = name.take(80)
                            persistComputers(ComputerStore.rename(computers, address, label))
                            service?.updateTargetName(computer.order, SavedTarget(label, address))
                        },
                        label = { Text(stringResource(R.string.local_name)) },
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.ctrl_enter), Modifier.weight(1f))
                        SkinSwitch(checked = computer.sendWithCtrl, onCheckedChange = { enabled ->
                            persistComputers(ComputerStore.setSendWithCtrl(computers, address, enabled))
                        })
                    }
                    val route = mappingRoutes[address]
                    SkinTextButton(
                        onClick = { if (route != null && service?.requestProfile(route) == true) mappingRoute = route },
                        enabled = route != null,
                        modifier = Modifier.heightIn(min = 48.dp),
                    ) { Text(stringResource(R.string.computer_mappings)) }
                    if (route == null) {
                        Text(stringResource(if (link == null) R.string.mappings_connect_first else R.string.mappings_unsupported))
                    }
                    if (!current && controlView?.active == null && !controlSwitchInProgress() && openingSwitch == null) {
                        SkinTextButton(onClick = { connectLegacy(computer) }, modifier = Modifier.heightIn(min = 48.dp)) {
                            Text(stringResource(R.string.connect_legacy))
                        }
                    }
                    SkinTextButton(onClick = { choosePairedComputer(address) }, modifier = Modifier.heightIn(min = 48.dp)) {
                        Text(stringResource(R.string.replace_paired))
                    }
                    SkinTextButton(onClick = { pendingRemoval = address }, modifier = Modifier.heightIn(min = 48.dp)) {
                        Text(stringResource(R.string.remove_saved))
                    }
                }
            }
        }
    }

    @Composable
    private fun FeedbackOptions() {
        FeedbackSwitch(stringResource(R.string.key_haptics), keyHaptics) {
            keyHaptics = it
            preferences.edit { putBoolean("keyHaptics", it) }
        }
        FeedbackSlider(stringResource(R.string.feedback_strength), strength.ordinal + 1, keyHaptics,
            onChange = { level ->
                strength = FeedbackStrength.entries[level - 1]
                keyFeedback.vibrate(strength)
            },
            onFinish = { preferences.edit { putString("feedbackStrength", strength.name) } },
        )
        FeedbackSwitch(stringResource(R.string.key_sounds), keySounds) {
            keySounds = it
            preferences.edit { putBoolean("keySounds", it) }
        }
        FeedbackSlider(stringResource(R.string.feedback_volume), soundLevel, keySounds,
            onChange = { soundLevel = it },
            onFinish = {
                preferences.edit { putInt("keySoundLevel", soundLevel) }
                if (keySounds && voiceRequest == null) keyFeedback.playClick(soundLevel)
            },
        )
        Text(stringResource(R.string.feedback_system), style = MaterialTheme.typography.bodySmall)
        SkinOutlinedButton(onClick = { feedback() }) { Text(stringResource(R.string.feedback_preview)) }
    }

    @Composable
    @OptIn(ExperimentalMaterial3Api::class)
    private fun FeedbackSlider(label: String, level: Int, enabled: Boolean, onChange: (Int) -> Unit, onFinish: () -> Unit) {
        val position = stringResource(R.string.feedback_level, level)
        val interactions = remember { MutableInteractionSource() }
        val track = skinImage(if (enabled) "controls/slider-track" else "controls/slider-track-disabled", "controls/slider-track")
        val thumbImage = skinImage(if (enabled) "controls/slider-thumb" else "controls/slider-thumb-disabled", "controls/slider-thumb")
        val line = MaterialTheme.colorScheme.onSurface
        val trackFill = MaterialTheme.colorScheme.surfaceVariant
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(label, Modifier.weight(1f))
            Text(position)
        }
        Slider(
            value = level.toFloat(),
            onValueChange = {
                val next = it.roundToInt().coerceIn(1, 5)
                if (next != level) onChange(next)
            },
            onValueChangeFinished = onFinish,
            enabled = enabled,
            valueRange = 1f..5f, steps = 3,
            interactionSource = interactions,
            thumb = {
                Box(Modifier.height(48.dp), contentAlignment = Alignment.Center) {
                    if (thumbImage == null) SliderDefaults.Thumb(interactionSource = interactions, enabled = enabled)
                    else Box(Modifier.size(width = 4.dp, height = 44.dp).background(line, RoundedCornerShape(2.dp))) {
                        SkinLayer(thumbImage, Modifier.matchParentSize())
                    }
                }
            },
            track = { slider ->
                if (track == null) SliderDefaults.Track(slider, enabled = enabled)
                else Canvas(Modifier.fillMaxWidth().height(16.dp)) {
                    drawRoundRect(trackFill, cornerRadius = androidx.compose.ui.geometry.CornerRadius(8.dp.toPx()))
                    drawSkin(track)
                    val rtl = layoutDirection == LayoutDirection.Rtl
                    val origin = if (rtl) size.width else 0f
                    val sign = if (rtl) -1 else 1
                    val fraction = (slider.value - 1f) / 4f
                    if (fraction > 0f) drawLine(
                        line, Offset(origin, center.y), Offset(origin + sign * size.width * fraction, center.y),
                        strokeWidth = 3.dp.toPx(), cap = StrokeCap.Round,
                    )
                }
            },
            modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).semantics {
                contentDescription = label
                stateDescription = position
            },
        )
    }

    @Composable
    private fun FeedbackSwitch(label: String, checked: Boolean, update: (Boolean) -> Unit) {
        Row(Modifier.fillMaxWidth().toggleable(value = checked, role = Role.Switch, onValueChange = update)
            .heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(label, Modifier.weight(1f))
            SkinSwitch(checked = checked, onCheckedChange = null)
        }
    }
}
