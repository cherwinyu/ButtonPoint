package com.clickpilot.mobile

import android.Manifest
import android.content.pm.PackageManager
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.net.Uri
import android.os.Binder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.setValue
import org.json.JSONObject
import com.clickpilot.mobile.control.ComputerStore
import com.clickpilot.mobile.control.ControlCoordinator
import com.clickpilot.mobile.control.ControlEntry
import java.util.UUID

internal enum class ConnectionPhase { DISCONNECTED, CONNECTING, READY }
internal val RFCOMM_RESUME_TOKEN = Regex("[0-9a-f]{64}")

internal sealed interface ProfileRoute {
    val address: String

    data class Legacy(override val address: String, val token: String) : ProfileRoute
    data class Control(override val address: String, val generation: Int) : ProfileRoute
}

/** Binding gives the UI access to this process-local transport. Only an explicit connect starts it. */
class RemoteSessionService : Service(), BluetoothClient.Listener {
    internal inner class LocalBinder : Binder() { val service get() = this@RemoteSessionService }
    internal data class Target(val slot: Int, val saved: SavedTarget, val token: String)

    internal val client = BluetoothClient(this, acceptComputerRequests = true)
    internal val coordinator = ControlCoordinator { SystemClock.elapsedRealtime() }
    internal var target: Target? = null
        private set
    internal var profile by mutableStateOf(RemoteProfile())
    private data class ControlProfile(val generation: Int, val profile: RemoteProfile)
    private val controlProfiles = mutableStateMapOf<String, ControlProfile>()

    internal fun profileFor(active: ControlCoordinator.Active?): RemoteProfile =
        if (active == null) profile else profileForRoute(ProfileRoute.Control(active.computerId, active.generation))

    internal fun profileRoute(address: String): ProfileRoute? {
        val computer = ComputerStore.computerId(address) ?: return null
        val generation = client.controlProfileGeneration(computer)
        if (generation != null) return ProfileRoute.Control(computer, generation)
        val legacy = target ?: return null
        return if (lastStatus == "ready" && ComputerStore.computerId(legacy.saved.address) == computer) {
            ProfileRoute.Legacy(computer, legacy.token)
        } else null
    }

    internal fun profileForRoute(route: ProfileRoute): RemoteProfile = when (route) {
        is ProfileRoute.Legacy -> if (target?.token == route.token) profile else RemoteProfile()
        is ProfileRoute.Control -> controlProfiles[route.address]?.takeIf { it.generation == route.generation }?.profile
            ?: RemoteProfile()
    }

    internal fun requestProfile(route: ProfileRoute): Boolean {
        if (profileRoute(route.address) != route) return false
        val requested = when (route) {
            is ProfileRoute.Legacy -> client.configGet()
            is ProfileRoute.Control -> client.configGet(route.address, route.generation)
        }
        if (requested) setProfileForRoute(route, profileForRoute(route).awaitingRefresh())
        return requested
    }

    internal fun saveProfile(route: ProfileRoute, revision: Int, bindings: JSONObject): Boolean {
        val current = profileForRoute(route)
        if (revision < 0 || current.revision != revision || profileRoute(route.address) != route) return false
        val requested = when (route) {
            is ProfileRoute.Legacy -> client.configUpdate(revision, bindings)
            is ProfileRoute.Control -> client.configUpdate(route.address, route.generation, revision, bindings)
        }
        if (requested) setProfileForRoute(route, current.awaitingSave())
        return requested
    }

    private fun setProfileForRoute(route: ProfileRoute, next: RemoteProfile) {
        when (route) {
            is ProfileRoute.Legacy -> if (target?.token == route.token) profile = next
            is ProfileRoute.Control -> storeControlProfile(route.address, route.generation, next)
        }
    }

    private val catalogIds by lazy {
        assets.open("action_catalog/actions.json").bufferedReader().use {
            ActionCatalog.ids(it.readText())
        }
    }
    private var lastStatus = "disconnected"
    private var capabilities: JSONObject? = null
    private data class ControlCapabilities(val computer: String, val generation: Int, val caps: JSONObject)
    private val latestControlCapabilities = LinkedHashMap<String, ControlCapabilities>()
    private var retainedActiveCapabilities: ControlCapabilities? = null
    private var observer: BluetoothClient.Listener? = null
    // A reply can arrive while a permission prompt or configuration change has
    // detached the page. Keep only its message cell for the pending handshake.
    private var pausedNotice: MutableState<Int?>? = null
    private val main = Handler(Looper.getMainLooper())
    private var recoveryDevice: BluetoothDevice? = null
    private var recoveryToken: String? = null
    private var recovery = RfcommRecovery()
    private var lastAdapterState: Int? = null
    private var recoveryPending: Runnable? = null
    private var wake: PowerManager.WakeLock? = null
    private var controlToken: String? = null
    private var incomingDeadline: Runnable? = null
    private var incomingObserver: BluetoothClient.Listener? = null
    internal var incomingPresentation by mutableStateOf(0L)
        private set
    internal var incomingControlOffer by mutableStateOf<ControlCoordinator.IncomingOffer?>(null)
        private set
    private val controlComputers = linkedMapOf<String, SavedTarget>()

    internal fun installControlComputers(records: List<ComputerStore.Computer>, viewedAddress: String?) {
        controlComputers.clear()
        for (record in records) {
            val id = ComputerStore.computerId(record.address) ?: continue
            controlComputers[id] = SavedTarget(record.alias, record.address)
        }
        coordinator.install(records, viewedAddress)
        if (controlToken != null) maintainControlSession() else refreshNotification()
    }

    internal fun hasControlForeground(): Boolean = controlToken != null
    private val screenOff = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == Intent.ACTION_SCREEN_OFF) {
                client.setInputEnabled(false)
                if (lastStatus == "reconnecting") disconnect()
                observer?.onMessage(JSONObject().put("type", "screen_off"))
            }
        }
    }
    private val adapterChanges = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != BluetoothAdapter.ACTION_STATE_CHANGED || (target == null && controlToken == null)) return
            val state = adapterState() // A broadcast wakes the state machine; it grants no authority.
            if (controlToken != null) {
                if (state != BluetoothAdapter.STATE_ON && state != BluetoothAdapter.STATE_TURNING_ON) {
                    disconnect(if (state == null) "error:bluetooth_permission" else "disconnected")
                }
                return
            }
            if (state == null) {
                disconnect("error:bluetooth_permission")
            } else if (state != BluetoothAdapter.STATE_ON && lastStatus == "ready" && recoveryToken != null) {
                client.suspendLink()
                if (!retryLink(0)) disconnect()
            } else if (state == BluetoothAdapter.STATE_ON && recovery.waitingForRadio && recoveryPending != null) {
                val device = recoveryDevice ?: return
                val token = recoveryToken ?: return
                scheduleRecovery(device, token, 0)
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        val filter = IntentFilter(Intent.ACTION_SCREEN_OFF)
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(screenOff, filter, RECEIVER_NOT_EXPORTED)
        else registerReceiver(screenOff, filter)
        val bluetoothFilter = IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED)
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(adapterChanges, bluetoothFilter, RECEIVER_EXPORTED)
        else registerReceiver(adapterChanges, bluetoothFilter)
    }

    override fun onBind(intent: Intent): IBinder = LocalBinder()

    internal fun attach(listener: BluetoothClient.Listener) {
        pausedNotice = null
        if (observer != null && observer !== listener) {
            client.setInputEnabled(false)
            observer?.onStatus("disconnected")
        }
        observer = listener
        refreshIncomingOffer()
        listener.onStatus(lastStatus)
        if (client.isReady()) replayCapabilities()?.let { caps ->
            val frame = JSONObject().put("type", "ready").put("capabilities", caps)
            val active = coordinator.snapshot().active
            if (active != null) {
                frame.put("computerId", active.computerId)
                frame.put("connectionGeneration", active.generation)
            }
            listener.onMessage(frame)
            if (active == null) client.configGet() else client.configGet(active.computerId, active.generation)
        }
    }

    internal fun owns(listener: BluetoothClient.Listener) = observer === listener
    internal fun detach(listener: BluetoothClient.Listener, notice: MutableState<Int?>? = null) {
        if (owns(listener)) {
            client.setInputEnabled(false)
            if (lastStatus == "reconnecting") disconnect()
            pausedNotice = notice?.takeIf { client.controlSwitchOpening() != null && coordinator.snapshot().active == null }
            observer = null
            refreshIncomingOffer()
        }
    }

    internal fun requestControl(saved: SavedTarget, device: BluetoothDevice?): Boolean = requestControl(saved) {
        if (device != null) client.connectControl(device, coordinator, saved.address)
    }

    internal fun requestControl(saved: SavedTarget, openTransport: () -> Unit): Boolean {
        val computer = ComputerStore.computerId(saved.address) ?: return false
        if (target != null) return false
        pausedNotice = null
        controlComputers[computer] = saved
        if (controlToken == null) {
            val token = UUID.randomUUID().toString()
            controlToken = token
            try {
                keepService()
                promoteControl(token)
                acquireWake()
            } catch (_: RuntimeException) {
                disconnect("error:foreground_service")
                return false
            }
        }
        try {
            openTransport()
        } catch (_: RuntimeException) {
            if (!client.hasControlConnections(controlComputers.keys)) disconnect("error:socket_unavailable")
            return false
        }
        val requested = client.requestControlWhenReady(coordinator, saved.address)
        if (!requested && !client.hasControlConnections(controlComputers.keys)) {
            disconnect("error:socket_unavailable")
        }
        return requested
    }

    internal fun connect(device: BluetoothDevice, slot: Int, saved: SavedTarget) {
        if (coordinator.snapshot().active != null) return
        pausedNotice = null
        controlToken = null
        clearRecovery()
        recoveryDevice = device
        val next = Target(slot, saved, UUID.randomUUID().toString())
        target = next
        profile = RemoteProfile()
        capabilities = null
        latestControlCapabilities.clear()
        retainedActiveCapabilities = null
        lastStatus = "connecting"
        try {
            // The caller has a bound foreground Activity. Promote this already-created service
            // immediately, before starting RFCOMM. A delayed start command never opens a socket.
            keepService()
            promote(next)
            acquireWake()
            client.connect(device)
        } catch (_: RuntimeException) {
            disconnect("error:foreground_service")
        }
    }

    private fun keepService() {
        startForegroundService(Intent(this, RemoteSessionService::class.java).setAction(KEEP))
    }

    @SuppressLint("WakelockTimeout")
    private fun acquireWake() {
        if (wake != null) return
        // Keep the authenticated heartbeat running until the last owned transport closes.
        wake = requireNotNull(getSystemService(PowerManager::class.java))
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ButtonPoint:BluetoothHeartbeat")
            .apply { acquire() }
    }

    internal fun disconnect(reason: String = "disconnected") {
        client.disconnect()
        finishSession(reason)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val token = target?.token ?: controlToken
        if (token == null) {
            stopSelfResult(startId)
        } else if (intent?.action == DISCONNECT && intent.data?.schemeSpecificPart == token) {
            disconnect()
        } else if (intent?.action == ACCEPT_CONTROL || intent?.action == REJECT_CONTROL) {
            val offer = incomingControlOffer
            val currentToken = controlToken
            if (offer != null && currentToken != null &&
                intent.data == incomingOfferUri(currentToken, offer)) {
                respondToControlOffer(offer, incomingPresentation, accept = intent.action == ACCEPT_CONTROL)
            }
        }
        return START_NOT_STICKY
    }

    override fun onStatus(status: String) {
        if (target == null) return
        if (status != "connecting" && status != "ready") {
            val transient = status in RECOVERABLE_LINK_ERRORS ||
                (status == "error:device_not_bonded" && lastStatus == "reconnecting" && recovery.retryMissingBond())
            if (transient && retryLink()) return
            finishSession(if (transient && lastStatus == "reconnecting") "error:resume_exhausted" else status)
            return
        }
        if (status == "connecting") {
            recovery.bondVerified()
            if (lastStatus == "reconnecting") return
        }
        if (status == "ready") {
            if (!client.isReady()) return
            recovery = RfcommRecovery()
        }
        lastStatus = status
        if (status == "ready") refreshNotification()
        if (target == null) return
        observer?.onStatus(status)
    }

    override fun onMessage(message: JSONObject) {
        val type = message.optString("type")
        val computer = message.optString("computerId").takeIf { message.has("connectionGeneration") && it.isNotEmpty() }
        if (type == "ready") {
            rememberCapabilities(message)
            if (computer == null) {
                recoveryToken = (message.opt("resume_token") as? String)?.takeIf {
                    recoveryDevice != null && RFCOMM_RESUME_TOKEN.matches(it)
                }
            }
            message.remove("resume_token")
        }
        if (type == "profile" || type == "ready") {
            val generation = message.optInt("connectionGeneration")
            val advertised = if (computer == null) null else controlProfiles[computer]
            if (advertised != null && advertised.generation > generation) return
            val original = if (computer == null) profile else advertised?.takeIf { it.generation == generation }?.profile
                ?: RemoteProfile()
            val data = message.optJSONObject("profile")
            val revision = data?.opt("revision") as? Int
            val map = data?.optJSONObject("bindings")
            val bindings = map?.keys()?.asSequence()?.associateWith { map.opt(it) as? String ?: "" }
            if (revision == null || revision < 0 || bindings == null || bindings.any { (id, value) -> id !in catalogIds || value !in catalogIds }) {
                if (computer == null) {
                    profile = original.awaitingRefresh()
                    if (type == "ready") observer?.onMessage(message)
                    observer?.onMessage(JSONObject().put("type", "profile_invalid"))
                    return
                }
                storeControlProfile(computer, generation, original.awaitingRefresh())
            } else {
                val conflict = computer != null && type == "profile" &&
                    message.opt("updated") == false && message.optString("code") == "profile_conflict"
                val accepted = if (conflict) RemoteProfile(revision, bindings) else original.receive(revision, bindings)
                if (accepted == null && type == "profile") return
                if (accepted != null) {
                    if (computer == null) profile = accepted else storeControlProfile(computer, generation, accepted)
                }
            }
        }
        if (type == "error") {
            val code = message.optString("code")
            if (code in setOf("action_mapping_changed", "profile_conflict", "invalid_profile")) {
                if (computer == null) {
                    profile = if (code == "action_mapping_changed") profile.awaitingRefresh() else RemoteProfile()
                    client.configGet()
                } else {
                    val generation = message.optInt("connectionGeneration")
                    val route = ProfileRoute.Control(computer, generation)
                    if (profileRoute(computer) == route) {
                        setProfileForRoute(route, RemoteProfile())
                        client.configGet(computer, generation)
                    }
                }
            }
        }
        if (type == "control_state" || type == "control_connect_failed" || (type == "ready" && computer != null)) {
            // BluetoothClient reports failure only for the matching, uncancelled
            // switch. Deliver before the last link closes and stops this service.
            if (pausedNotice != null && client.controlSwitchOpening() == null) {
                if (type == "control_connect_failed" && !client.isReady() && coordinator.snapshot().active == null) {
                    pausedNotice?.value = controlConnectionErrorResource(message.optString("code"))
                }
                pausedNotice = null
            }
            pruneRetainedCapabilities()
            maintainControlSession()
            refreshIncomingOffer()
        }
        observer?.onMessage(message)
    }

    private fun maintainControlSession() {
        if (controlToken == null) return
        if (client.hasControlConnections(controlComputers.keys)) refreshNotification()
        else disconnect()
    }

    internal fun respondToControlOffer(
        offer: ControlCoordinator.IncomingOffer,
        presentation: Long,
        accept: Boolean,
    ): Boolean {
        if (controlToken == null || incomingControlOffer != offer || presentation != incomingPresentation) return false
        val sent = client.respondToControlOffer(offer, accept)
        refreshIncomingOffer()
        refreshNotification()
        observer?.onMessage(JSONObject().put("type", "control_state"))
        return sent
    }

    internal fun controlComputerName(computerId: String): String {
        val saved = controlComputers[computerId]
        return if (saved != null && saved.name.isNotBlank()) saved.name else computerId.takeLast(4)
    }

    private fun refreshIncomingOffer() {
        val current = if (controlToken == null) null else coordinator.incomingOffer()
        if (incomingControlOffer != current || incomingObserver !== observer) {
            incomingPresentation += 1
            incomingObserver = observer
        }
        if (incomingControlOffer != current) {
            incomingDeadline?.let(main::removeCallbacks)
            incomingDeadline = null
            incomingControlOffer = current
            if (current != null) {
                val deadline = Runnable {
                    coordinator.tick()
                    refreshIncomingOffer()
                    refreshNotification()
                    observer?.onMessage(JSONObject().put("type", "control_state"))
                }
                incomingDeadline = deadline
                main.postDelayed(deadline, (current.deadlineAt - SystemClock.elapsedRealtime()).coerceAtLeast(0L))
            }
        }
        val manager = getSystemService(NotificationManager::class.java) ?: return
        val token = controlToken
        if (current == null || token == null || observer != null) {
            manager.cancel(INCOMING_NOTICE)
        } else {
            showIncomingNotice(manager, token, current)
        }
    }

    private fun incomingOfferUri(token: String, offer: ControlCoordinator.IncomingOffer): Uri =
        Uri.Builder().scheme("clickpilot").authority("control-offer")
            .appendPath(token).appendPath(offer.requestId).appendPath(offer.computerId)
            .appendPath(offer.generation.toString()).appendPath(incomingPresentation.toString()).build()

    private fun showIncomingNotice(
        manager: NotificationManager,
        token: String,
        offer: ControlCoordinator.IncomingOffer,
    ) {
        val remaining = offer.deadlineAt - SystemClock.elapsedRealtime()
        if (remaining <= 0L) return
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val localized = AppLanguage.localizedContext(this)
        manager.createNotificationChannel(NotificationChannel(INCOMING_CHANNEL,
            localized.getString(R.string.control_offer_title), NotificationManager.IMPORTANCE_HIGH))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        fun action(value: String): PendingIntent = PendingIntent.getService(this, 0,
            Intent(this, RemoteSessionService::class.java).setAction(value).setData(incomingOfferUri(token, offer)),
            PendingIntent.FLAG_IMMUTABLE)
        val keep = action(REJECT_CONTROL)
        val previous = offer.previous?.let { controlComputerName(it.computerId) }.orEmpty()
        val text = localized.getString(R.string.control_offer_busy_body, controlComputerName(offer.computerId), previous)
        manager.notify(INCOMING_NOTICE, Notification.Builder(this, INCOMING_CHANNEL)
            .setSmallIcon(R.drawable.ic_session_status)
            .setContentTitle(localized.getString(R.string.control_offer_title))
            .setContentText(text).setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open).setDeleteIntent(keep)
            .setTimeoutAfter(remaining).setOnlyAlertOnce(true)
            .addAction(Notification.Action.Builder(null, localized.getString(R.string.control_offer_keep), keep).build())
            .addAction(Notification.Action.Builder(null, localized.getString(R.string.control_offer_accept),
                action(ACCEPT_CONTROL)).build()).build())
    }

    private fun storeControlProfile(computer: String, generation: Int, current: RemoteProfile) {
        controlProfiles[computer] = ControlProfile(generation, current)
        if (controlProfiles.size > ComputerStore.CAPACITY) {
            val active = coordinator.snapshot().active?.computerId
            controlProfiles.keys.firstOrNull { it != active && it != computer }?.let(controlProfiles::remove)
        }
    }

    internal fun storedCapabilities(computerId: String, generation: Int): JSONObject? {
        val latest = latestControlCapabilities[computerId]
        val entry = if (latest?.generation == generation) latest else retainedActiveCapabilities
        return entry?.takeIf { it.computer == computerId && it.generation == generation }
            ?.let { JSONObject(it.caps.toString()) }
    }

    private fun rememberCapabilities(message: JSONObject) {
        val caps = JSONObject((message.optJSONObject("capabilities") ?: JSONObject()).toString())
        val computer = message.optString("computerId")
        if (computer.isEmpty()) {
            capabilities = caps
            return
        }
        val generation = message.optInt("connectionGeneration", -1)
        if (generation <= 0) return
        val latest = latestControlCapabilities[computer]
        if (latest != null && generation < latest.generation) return
        val active = coordinator.snapshot().active
        pruneRetainedCapabilities(active)
        if (latest != null && latest.generation != generation &&
            active?.computerId == computer && active.generation == latest.generation) {
            retainedActiveCapabilities = latest
        }
        latestControlCapabilities[computer] = ControlCapabilities(computer, generation, caps)
        if (latestControlCapabilities.size > ComputerStore.CAPACITY) {
            latestControlCapabilities.keys.firstOrNull { it != active?.computerId && it != computer }
                ?.let(latestControlCapabilities::remove)
        }
    }

    private fun pruneRetainedCapabilities(active: ControlCoordinator.Active? = coordinator.snapshot().active) {
        val previous = retainedActiveCapabilities ?: return
        if (active?.computerId != previous.computer || active.generation != previous.generation) {
            retainedActiveCapabilities = null
        }
    }

    private fun replayCapabilities(): JSONObject? {
        val active = coordinator.snapshot().active ?: return capabilities
        return storedCapabilities(active.computerId, active.generation)
    }

    private fun retryLink(delayMs: Long? = null): Boolean {
        val device = recoveryDevice ?: return false
        val token = recoveryToken ?: return false
        val backoff = recovery.backoffMs() ?: return false
        if (observer == null || getSystemService(PowerManager::class.java)?.isInteractive != true) return false
        Log.i("ButtonPointRecovery", "state=reconnecting attempts=${recovery.attempts} ms=${SystemClock.elapsedRealtime()}")
        capabilities = null
        latestControlCapabilities.clear()
        retainedActiveCapabilities = null
        controlProfiles.clear()
        profile = RemoteProfile()
        lastStatus = "reconnecting"
        refreshNotification()
        if (target == null) return true
        observer?.onStatus(lastStatus)
        scheduleRecovery(device, token, delayMs ?: backoff)
        return true
    }

    private fun scheduleRecovery(device: BluetoothDevice, token: String, delayMs: Long) {
        recoveryPending?.let(main::removeCallbacks)
        val retry = Runnable {
            recoveryPending = null
            if (observer == null || getSystemService(PowerManager::class.java)?.isInteractive != true) {
                disconnect()
                return@Runnable
            }
            val state = adapterState()
            if (state == null) {
                disconnect("error:bluetooth_permission")
                return@Runnable
            }
            when (recovery.step(SystemClock.elapsedRealtime(), state == BluetoothAdapter.STATE_ON)) {
                RfcommRecovery.Step.EXHAUSTED -> finishSession("error:resume_exhausted")
                RfcommRecovery.Step.WAIT_FOR_RADIO -> scheduleRecovery(device, token, 500)
                RfcommRecovery.Step.CONNECT -> {
                    Log.i("ButtonPointRecovery", "state=attempt attempt=${recovery.attempts} ms=${SystemClock.elapsedRealtime()}")
                    client.connect(device, token)
                }
            }
        }
        recoveryPending = retry
        main.postDelayed(retry, delayMs)
    }

    @SuppressLint("MissingPermission")
    private fun adapterState(): Int? = try {
        getSystemService(BluetoothManager::class.java)?.adapter?.state?.also { state ->
            if (state != lastAdapterState) {
                Log.i("ButtonPointRecovery", "adapter_state=$state ms=${SystemClock.elapsedRealtime()}")
                lastAdapterState = state
            }
        }
    } catch (_: SecurityException) {
        null
    }

    private fun clearRecovery() {
        recoveryPending?.let(main::removeCallbacks)
        recoveryPending = null
        recoveryDevice = null
        recoveryToken = null
        recovery = RfcommRecovery()
        lastAdapterState = null
    }

    private fun finishSession(status: String) {
        pausedNotice = null
        Log.i("ButtonPointRecovery", "state=complete status=$status attempts=${recovery.attempts} ms=${SystemClock.elapsedRealtime()}")
        clearRecovery()
        target = null
        controlToken = null
        refreshIncomingOffer()
        capabilities = null
        latestControlCapabilities.clear()
        retainedActiveCapabilities = null
        controlProfiles.clear()
        profile = RemoteProfile()
        lastStatus = status
        wake?.let { if (it.isHeld) it.release() }
        wake = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
        observer?.onStatus(status)
    }

    internal fun notificationsVisible(): Boolean {
        val manager = getSystemService(NotificationManager::class.java) ?: return false
        return manager.areNotificationsEnabled() &&
            manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
    }

    internal fun updateTargetName(slot: Int, saved: SavedTarget) {
        val current = target ?: return
        if (current.slot == slot && current.saved.address == saved.address && current.saved.name != saved.name) {
            target = current.copy(saved = saved)
            refreshNotification()
        }
    }

    internal fun refreshNotification() {
        try {
            val legacy = target
            val control = controlToken
            if (legacy != null) promote(legacy) else if (control != null) promoteControl(control)
        } catch (_: RuntimeException) {
            disconnect("error:foreground_service")
        }
    }

    private fun promote(active: Target) {
        val localized = AppLanguage.localizedContext(this)
        val state = when (lastStatus) {
            "ready" -> R.string.session_connected
            "reconnecting" -> R.string.session_reconnecting
            else -> R.string.session_connecting
        }
        promoteNotification(localized, localized.getString(state, active.saved.name),
            localized.getString(R.string.session_return), active.token)
    }

    private fun promoteControl(token: String) {
        val localized = AppLanguage.localizedContext(this)
        val snapshot = coordinator.snapshot()
        val active = snapshot.active
        val online = controlComputers.keys.count(client::controlReady)
        val name = active?.let { controlComputers[it.computerId]?.name }
            ?.takeIf(String::isNotBlank) ?: localized.getString(R.string.bluetooth_computer)
        val title = when {
            active != null -> localized.getString(R.string.session_connected, name)
            online > 0 -> localized.resources.getQuantityString(R.plurals.control_online_count, online, online)
            else -> localized.getString(R.string.control_session_opening)
        }
        val detail = when (snapshot.phase) {
            ControlCoordinator.Phase.COMMITTING -> localized.getString(R.string.control_committing)
            ControlCoordinator.Phase.AWAITING, ControlCoordinator.Phase.PROCEEDING ->
                ControlEntry.headline(snapshot, localized.resources.configuration.locales[0].language)
            else -> localized.getString(R.string.session_return)
        }
        promoteNotification(localized, title, detail, token)
    }

    private fun promoteNotification(localized: Context, title: String, detail: String, token: String) {
        val manager = requireNotNull(getSystemService(NotificationManager::class.java))
        manager.createNotificationChannel(NotificationChannel(CHANNEL, localized.getString(R.string.session_channel),
            NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 0, Intent(this, RemoteSessionService::class.java)
            .setAction(DISCONNECT).setData(Uri.fromParts("clickpilot", token, null)), PendingIntent.FLAG_IMMUTABLE)
        val builder = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_session_status).setContentTitle(title)
            .setContentText(detail).setContentIntent(open)
            .setOngoing(true).setOnlyAlertOnce(true).setCategory(Notification.CATEGORY_SERVICE)
            .addAction(Notification.Action.Builder(null, localized.getString(R.string.session_disconnect), stop).build())
        if (Build.VERSION.SDK_INT >= 31) builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
        val notification = builder.build()
        if (Build.VERSION.SDK_INT >= 29) startForeground(NOTICE, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        else startForeground(NOTICE, notification)
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        refreshNotification()
        refreshIncomingOffer()
    }

    override fun onDestroy() {
        clearRecovery()
        observer = null
        pausedNotice = null
        target = null
        controlToken = null
        refreshIncomingOffer()
        unregisterReceiver(screenOff)
        unregisterReceiver(adapterChanges)
        client.close()
        wake?.let { if (it.isHeld) it.release() }
        wake = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }

    private companion object {
        const val KEEP = "com.clickpilot.mobile.KEEP_SESSION"
        const val DISCONNECT = "com.clickpilot.mobile.DISCONNECT_SESSION"
        const val ACCEPT_CONTROL = "com.clickpilot.mobile.ACCEPT_CONTROL"
        const val REJECT_CONTROL = "com.clickpilot.mobile.REJECT_CONTROL"
        const val CHANNEL = "bluetooth_session"
        const val INCOMING_CHANNEL = "incoming_control"
        const val NOTICE = 41
        const val INCOMING_NOTICE = 42
        val RECOVERABLE_LINK_ERRORS = setOf(
            "error:write_failed", "error:read_or_connect_failed", "error:timeout", "error:socket_unavailable",
        )
    }
}
