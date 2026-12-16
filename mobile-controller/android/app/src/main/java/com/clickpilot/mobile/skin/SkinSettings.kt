package com.clickpilot.mobile.skin

import android.content.Context
import android.net.Uri
import android.view.KeyEvent
import com.clickpilot.mobile.BuildConfig
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import com.clickpilot.mobile.R
import com.clickpilot.mobile.RemoteTheme
import java.io.File
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal data class SkinOperation(
    val completion: Int?,
    val action: suspend () -> Unit,
)

internal class SkinSession(
    val repository: SkinRepository,
    private val otherInputActive: () -> Boolean = { false },
) {
    var pending by mutableStateOf<SkinOperation?>(null)
        private set
    var running by mutableStateOf(false)
        private set
    var inputActive by mutableStateOf(false)
        internal set
    private val pressedKeys = mutableSetOf<Int>()
    var hardwareKeyActive by mutableStateOf(false)
        private set
    var renderedState by mutableStateOf<SkinState?>(null)
        internal set
    var settingsExpanded by mutableStateOf(false)
    var inspecting by mutableStateOf(false)
    var candidate by mutableStateOf<PendingSkin?>(null)
    var updateTarget by mutableStateOf<String?>(null)
    var operationMessage by mutableStateOf<Int?>(null)
    var lastError by mutableStateOf<SkinError?>(null)

    val blocked: Boolean
        get() = inputActive || hardwareKeyActive || otherInputActive()

    suspend fun <T> withInputGate(action: suspend () -> T): T =
        withContext(SkinCommitGate { snapshotFlow { blocked }.first { !it } }) { action() }

    fun observeKey(event: KeyEvent) {
        when (event.action) {
            KeyEvent.ACTION_DOWN -> pressedKeys.add(event.keyCode)
            KeyEvent.ACTION_UP -> pressedKeys.remove(event.keyCode)
        }
        hardwareKeyActive = pressedKeys.isNotEmpty()
    }

    fun clearKeys() {
        pressedKeys.clear()
        hardwareKeyActive = false
    }

    fun enqueue(completion: Int? = R.string.skin_applied, action: suspend () -> Unit) {
        operationMessage = null
        lastError = null
        pending = SkinOperation(completion, action)
    }

    fun cancelWaiting() {
        if (pending == null) return
        pending = null
        operationMessage = R.string.skin_wait_canceled
    }

    suspend fun applyPending() {
        if (running || blocked) return
        val request = pending ?: return
        pending = null
        running = true
        try {
            withInputGate(request.action)
            operationMessage = request.completion
        } catch (error: SkinError) {
            lastError = error
        } catch (error: IOException) {
            operationMessage = R.string.skin_io_error
        } finally {
            running = false
        }
    }
}

// This observer never consumes events or changes any gesture's pointerInput keys.
// Wait past Final so an up event reaches the current action before a new snapshot is drawn.
private fun Modifier.observeHeldInput(session: SkinSession): Modifier =
    onPreviewKeyEvent {
        session.observeKey(it.nativeKeyEvent)
        false
    }.pointerInput(session) {
        try {
            awaitEachGesture {
                awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                session.inputActive = true
                try {
                    do {
                        val event = awaitPointerEvent(PointerEventPass.Final)
                    } while (event.changes.any { it.pressed })
                } finally {
                    session.inputActive = false
                }
            }
        } finally {
            session.inputActive = false
        }
    }

internal data class SkinDocuments(
    val chooseArchive: (updateTarget: String?) -> Unit,
    val exportTemplate: () -> Unit,
    val exportAuthorTemplate: (SkinTemplateOptions) -> Unit = {},
)

internal val LocalSkinState = compositionLocalOf { SkinState() }
internal val LocalSkinDark = compositionLocalOf<Boolean?> { null }

@Composable
internal fun SkinHost(
    otherInputActive: () -> Boolean,
    content: @Composable (SkinSession, Modifier, SkinDocuments) -> Unit,
) {
    val context = LocalContext.current.applicationContext
    val repository = remember(context) { SkinRepository.get(context) }
    val currentInputState by rememberUpdatedState(otherInputActive)
    val session = remember(repository) { SkinSession(repository) { currentInputState() } }
    val scope = rememberCoroutineScope()
    val state by repository.state.collectAsState()
    val dark = isSystemInDarkTheme()
    var visibleSystemDark by remember { mutableStateOf(dark) }
    var initialized by remember { mutableStateOf(false) }
    var lastSystemDark by remember { mutableStateOf(dark) }
    val blocked = session.blocked
    LaunchedEffect(dark, blocked) {
        if (!blocked) visibleSystemDark = dark
    }
    val focused = LocalWindowInfo.current.isWindowFocused
    LaunchedEffect(focused) { if (!focused) session.clearKeys() }
    val documents = createDocumentLaunchers(session)
    LaunchedEffect(repository) {
        try {
            repository.start(dark)
        } catch (error: SkinError) {
            session.lastError = error
        } catch (error: IOException) {
            session.operationMessage = R.string.skin_io_error
        } finally {
            initialized = true
        }
    }
    LaunchedEffect(dark, blocked, initialized, session.running) {
        if (initialized && !blocked && !session.running && lastSystemDark != dark) {
            try {
                session.withInputGate { repository.setSystemDark(dark) }
                lastSystemDark = dark
            } catch (error: SkinError) {
                session.lastError = error
            } catch (error: IOException) {
                session.operationMessage = R.string.skin_io_error
            }
        }
    }
    LaunchedEffect(blocked, initialized, session.pending, session.running) {
        if (initialized && !blocked && session.pending != null && !session.running) {
            scope.launch { session.applyPending() }
        }
    }
    LaunchedEffect(state, blocked, initialized) {
        // Events may arrive while background preparation finishes. Retain the complete
        // previously drawn snapshot until the last pointer has released.
        if (!blocked && initialized) session.renderedState = state
    }
    val rendered = session.renderedState
    // A catalog transition to the built-in system theme is visually identical to initial
    // composition. Avoid invalidating every input subtree on that startup bookkeeping.
    val artwork = rendered?.takeIf { it.activeId != null || it.themeMode != SkinThemeMode.SYSTEM }?.assets
    CompositionLocalProvider(
        LocalSkinAssets provides artwork,
        LocalSkinDark provides visibleSystemDark,
        LocalSkinState provides state,
    ) {
        content(session, Modifier.observeHeldInput(session), documents)
    }
}

@Composable
internal fun SkinNotice(session: SkinSession, state: SkinState) {
    val error = session.lastError ?: state.recoveryError
    val message = when {
        session.pending != null -> stringResource(R.string.skin_wait)
        session.running -> stringResource(R.string.skin_working)
        session.renderedState != null && session.renderedState?.assets?.generation != state.assets.generation ->
            stringResource(R.string.skin_finishing_switch)
        error != null -> skinErrorMessage(error)
        else -> session.operationMessage?.let { stringResource(it) }
    } ?: return
    Column(Modifier.semantics { liveRegion = LiveRegionMode.Polite }) {
        Text(message, style = MaterialTheme.typography.bodySmall)
        if (session.pending != null) TextButton(onClick = session::cancelWaiting) {
            Text(stringResource(R.string.skin_cancel_wait))
        }
    }
}

@Composable
private fun skinErrorMessage(error: SkinError): String {
    val reason = when (error.code) {
        "no_assets" -> R.string.skin_error_no_assets
        "format_version", "contract_version" -> R.string.skin_error_version
        "package_type" -> R.string.skin_error_extension
        "read", "storage" -> R.string.skin_io_error
        "archive_limit", "entry_limit", "image_budget", "png_limit", "ratio", "total_limit" -> R.string.skin_error_limits
        "manifest_missing", "manifest_limit", "manifest" -> R.string.skin_error_manifest
        "root" -> R.string.skin_error_root
        "duplicate", "path_conflict" -> R.string.skin_error_duplicate
        "path", "entry_type", "nested_archive", "compression" -> R.string.skin_error_archive_entry
        "archive", "size", "crc" -> R.string.skin_error_archive
        "png", "animated_png" -> R.string.skin_error_png
        "dimensions" -> R.string.skin_error_dimensions
        "palette_solid" -> R.string.skin_error_palette_solid
        "palette_contrast" -> R.string.skin_error_palette_contrast
        "pending_expired", "stale_target" -> R.string.skin_error_stale
        "active_delete" -> R.string.skin_error_active_delete
        "no_rollback" -> R.string.skin_error_no_rollback
        "storage_limit" -> R.string.skin_error_storage_limit
        "name" -> R.string.skin_error_name
        else -> R.string.skin_error_invalid
    }
    val file = error.path?.let { "${stringResource(R.string.skin_error_file)} $it" }
    val actual = error.actual?.let { "${stringResource(R.string.skin_error_actual)} $it" }
    val expected = error.expected?.let { "${stringResource(R.string.skin_error_expected)} $it" }
    return listOfNotNull(stringResource(reason), file, actual, expected).joinToString("\n")
}

@Composable
internal fun RestoreAppearance(session: SkinSession, modifier: Modifier = Modifier) {
    // This control stays discoverable even if an imported texture depicts misleading content.
    OutlinedButton(
        onClick = { session.enqueue(R.string.skin_restored) { session.repository.select(null) } },
        modifier = modifier.background(Color(0xFFF5F5F5), RoundedCornerShape(22.dp)).heightIn(min = 48.dp),
        colors = ButtonDefaults.outlinedButtonColors(
            containerColor = Color(0xFFF5F5F5), contentColor = Color(0xFF181818),
        ),
    ) { Text(stringResource(R.string.skin_restore)) }
}

// These launchers stay mounted even when the Activity unbinds the remote service while
// the system document picker is in the foreground.
@Composable
private fun createDocumentLaunchers(session: SkinSession): SkinDocuments {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var requestedUpdate by rememberSaveable { mutableStateOf<String?>(null) }
    var requestedExport by rememberSaveable { mutableStateOf<String?>(null) }
    val openArchive = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val target = requestedUpdate
        requestedUpdate = null
        if (uri != null) {
            session.settingsExpanded = true
            session.inspecting = true
            session.lastError = null
            session.operationMessage = null
            scope.launch {
                try {
                    session.candidate?.let { session.repository.discard(it) }
                    session.candidate = null
                    session.updateTarget = target
                    session.candidate = session.repository.prepareImport(uri)
                } catch (error: SkinError) {
                    session.lastError = error
                } catch (error: IOException) {
                    session.operationMessage = R.string.skin_io_error
                } finally {
                    session.inspecting = false
                }
            }
        }
    }
    val saveTemplate = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) { uri ->
        val options = requestedExport
        requestedExport = null
        if (uri != null) {
            session.settingsExpanded = true
            scope.launch {
                session.operationMessage = try {
                    exportTemplate(context, uri, options)
                    R.string.skin_template_saved
                } catch (_: IOException) {
                    R.string.skin_template_failed
                } catch (_: SecurityException) {
                    R.string.skin_template_failed
                } catch (_: SkinError) {
                    R.string.skin_template_failed
                }
            }
        }
    }
    return remember(openArchive, saveTemplate) {
        SkinDocuments(
            chooseArchive = { target ->
                requestedUpdate = target
                openArchive.launch(arrayOf("*/*"))
            },
            exportTemplate = { saveTemplate.launch(ANDROID_SKIN_TEMPLATE) },
            exportAuthorTemplate = { options ->
                try {
                    requestedExport = options.encode()
                    session.lastError = null
                    saveTemplate.launch("ButtonPoint-Skin-Template-${options.platform}.zip")
                } catch (error: SkinError) {
                    session.lastError = error
                }
            },
        )
    }
}

@Composable
internal fun AppearanceSettings(session: SkinSession, state: SkinState, documents: SkinDocuments) {
    val artwork = skinImage("surfaces/panel")
    val fill = MaterialTheme.colorScheme.background
    Column(
        Modifier.fillMaxWidth().background(fill).skinBackground(artwork).padding(horizontal = 4.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        AppearanceActions(session, state, documents, artwork != null)
    }
}

@Composable
private fun AppearanceActions(session: SkinSession, state: SkinState, documents: SkinDocuments, textured: Boolean) {
    val scope = rememberCoroutineScope()
    val rendered = session.renderedState
    var details by remember { mutableStateOf(false) }
    var creatorGuide by remember { mutableStateOf(false) }
    var managedId by remember { mutableStateOf<String?>(null) }
    var editingId by remember { mutableStateOf<String?>(null) }
    var draft by remember { mutableStateOf("") }
    var preview by remember { mutableStateOf<SkinPreviewRequest?>(null) }
    val disabled = session.running || session.inspecting || rendered?.assets?.generation != state.assets.generation
    val current = rendered?.installed?.firstOrNull { it.id == rendered.activeId }
    val eva08Active = rendered?.activeId == EVA08_ID
    val currentName = if (eva08Active) "EVA 08" else current?.name ?: stringResource(R.string.skin_default)
    val labelBacking = Modifier.readable(textured, MaterialTheme.colorScheme.background)
    preview?.let { SkinPreviewDialog(it, rendered?.assets?.dark ?: isSystemInDarkTheme()) { preview = null } }
    Text(
        stringResource(R.string.skin_current, currentName),
        modifier = labelBacking,
        style = MaterialTheme.typography.bodyMedium,
    )
    Column(Modifier.fillMaxWidth().selectableGroup()) {
        for ((mode, label) in listOf(
            SkinThemeMode.SYSTEM to R.string.skin_theme_system,
            SkinThemeMode.LIGHT to R.string.skin_theme_light,
            SkinThemeMode.DARK to R.string.skin_theme_dark,
        )) {
            val selected = (rendered?.themeMode ?: SkinThemeMode.SYSTEM) == mode
            SkinOption(selected, !disabled, { session.enqueue { session.repository.setThemeMode(mode) } }) {
                SkinRadio(selected, !disabled)
                Text(stringResource(label), Modifier.padding(start = 12.dp).then(labelBacking))
            }
        }
    }
    if (BuildConfig.PRIVATE_BUILTIN_SKINS) {
        Column(Modifier.fillMaxWidth().selectableGroup()) {
            SkinOption(eva08Active, !disabled, { session.enqueue { session.repository.select(EVA08_ID) } }) {
                SkinRadio(eva08Active, !disabled)
                Text(stringResource(R.string.skin_eva08_builtin), Modifier.padding(start = 12.dp).then(labelBacking))
            }
        }
        SkinTextButton(
            onClick = {
                preview = SkinPreviewRequest("EVA 08") { dark -> session.repository.previewInstalled(EVA08_ID, dark) }
            },
            enabled = !disabled,
        ) { Text(stringResource(R.string.skin_preview_eva08)) }
    }
    RestoreAppearance(session)
    SkinOutlinedButton(
        onClick = { documents.chooseArchive(null) },
        modifier = Modifier.heightIn(min = 48.dp),
        enabled = !disabled && session.pending == null,
    ) { Text(stringResource(R.string.skin_import)) }
    if (session.inspecting) Text(stringResource(R.string.skin_inspecting), labelBacking.semantics { liveRegion = LiveRegionMode.Polite })
    SkinNotice(session, state)
    session.candidate?.let { pending ->
        val sameName = pending.sameNames
        val exactContent = pending.duplicates
        val explicitTarget = state.installed.firstOrNull { it.id == session.updateTarget }
        Text(stringResource(R.string.skin_import_ready, pending.name), labelBacking, style = MaterialTheme.typography.titleSmall)
        SkinPackageMetadata(pending.metadata, labelBacking)
        SkinTextButton(
            onClick = {
                preview = SkinPreviewRequest(pending.name, pending.metadata) { dark ->
                    session.repository.previewCandidate(pending, dark)
                }
            },
            enabled = !disabled,
        ) { Text(stringResource(R.string.skin_preview)) }
        if (pending.warnings.isNotEmpty()) {
            Text(stringResource(R.string.skin_warnings, pending.warnings.size), labelBacking)
            pending.warnings.forEach { warning ->
                Text(stringResource(R.string.skin_orphan_state, warning.path), labelBacking, style = MaterialTheme.typography.bodySmall)
            }
        }
        for (existing in exactContent.filter { explicitTarget == null || it.id == explicitTarget.id }) {
            SkinOutlinedButton(
                onClick = {
                    session.enqueue {
                        session.repository.select(existing.id)
                        session.repository.discard(pending)
                        session.candidate = null
                    }
                },
                enabled = !disabled,
            ) { Text(stringResource(R.string.skin_use_existing, existing.name)) }
        }
        val updateTargets = explicitTarget?.let(::listOf) ?: sameName
        for (existing in updateTargets.filterNot { item -> exactContent.any { it.id == item.id } }) {
            SkinOutlinedButton(
                onClick = {
                    session.enqueue(R.string.skin_updated) {
                        val item = session.repository.install(pending, existing.id)
                        session.candidate = null
                        session.repository.select(item.id)
                    }
                },
                enabled = !disabled,
            ) { Text(stringResource(R.string.skin_replace, existing.name)) }
        }
        if (exactContent.isEmpty()) {
            SkinOutlinedButton(
                onClick = {
                    session.enqueue {
                        val item = session.repository.install(pending)
                        session.candidate = null
                        session.repository.select(item.id)
                    }
                },
                enabled = !disabled,
            ) { Text(stringResource(if (sameName.isEmpty()) R.string.skin_install_apply else R.string.skin_save_as)) }
        }
        SkinTextButton(
            onClick = {
                session.cancelWaiting()
                session.candidate = null
                scope.launch { session.repository.discard(pending) }
            },
            enabled = !disabled,
        ) { Text(stringResource(R.string.cancel)) }
    }
    if (state.installed.isNotEmpty()) {
        Text(stringResource(R.string.skin_installed), labelBacking, style = MaterialTheme.typography.titleSmall)
        state.installed.forEach { skin ->
            val active = skin.id == current?.id
            val image = skinStateImage("controls/list", if (active) "selected" else "normal")
            Column(
                Modifier.fillMaxWidth().skinBackground(image).padding(horizontal = 4.dp),
                verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                Text(
                    if (active) stringResource(R.string.skin_current, skin.name) else skin.name,
                    Modifier.readable(image != null || textured, MaterialTheme.colorScheme.surface),
                )
                if (!active) SkinTextButton(
                    onClick = { session.enqueue { session.repository.select(skin.id) } },
                    enabled = !disabled,
                ) { Text(stringResource(R.string.skin_apply)) }
                val managing = managedId == skin.id
                SkinTextButton(onClick = { managedId = if (managing) null else skin.id }) {
                    Text(stringResource(if (managing) R.string.skin_hide_management else R.string.skin_manage))
                }
                if (managing) {
                    SkinPackageMetadata(skin.metadata, labelBacking)
                    SkinTextButton(
                        onClick = {
                            preview = SkinPreviewRequest(skin.name, skin.metadata) { dark ->
                                session.repository.previewInstalled(skin.id, dark)
                            }
                        },
                        enabled = !disabled,
                    ) { Text(stringResource(R.string.skin_preview)) }
                    SkinTextButton(
                        onClick = { documents.chooseArchive(skin.id) },
                        enabled = !disabled && session.pending == null,
                    ) { Text(stringResource(R.string.skin_update)) }
                    if (skin.canRollback) SkinTextButton(
                        onClick = { session.enqueue(R.string.skin_rolled_back) { session.repository.rollback(skin.id) } },
                        enabled = !disabled,
                    ) { Text(stringResource(R.string.skin_rollback)) }
                    if (!active) SkinTextButton(
                        onClick = { session.enqueue(R.string.skin_deleted) { session.repository.remove(skin.id) } },
                        enabled = !disabled,
                    ) { Text(stringResource(R.string.skin_delete)) }
                    if (editingId == skin.id) {
                        SkinField(draft, { draft = it.take(80) }, { Text(stringResource(R.string.skin_name)) })
                        SkinTextButton(
                            onClick = {
                                val name = draft.trim()
                                session.enqueue(R.string.skin_renamed) {
                                    session.repository.rename(skin.id, name)
                                    editingId = null
                                }
                            },
                            enabled = !disabled && draft.isNotBlank(),
                        ) { Text(stringResource(R.string.save)) }
                        SkinTextButton(onClick = { editingId = null }) { Text(stringResource(R.string.cancel)) }
                    } else SkinTextButton(
                        onClick = { draft = skin.name; editingId = skin.id },
                        enabled = !disabled,
                    ) { Text(stringResource(R.string.skin_rename)) }
                }
            }
        }
    }
    if (current != null) {
        val missing = rendered?.assets?.missing.orEmpty()
        SkinTextButton(onClick = { details = !details }) {
            Text(stringResource(R.string.skin_missing, missing.size))
        }
        if (details) {
            missing.forEach { Text(it, labelBacking, style = MaterialTheme.typography.bodySmall) }
            rendered?.warnings.orEmpty().forEach {
                Text(stringResource(R.string.skin_orphan_state, it.path), style = MaterialTheme.typography.bodySmall)
            }
        }
    }
    SkinTextButton(
        onClick = documents.exportTemplate,
        enabled = !disabled,
    ) { Text(stringResource(R.string.skin_template)) }
    SkinTextButton(onClick = { creatorGuide = !creatorGuide }) { Text(stringResource(R.string.skin_guide)) }
    if (creatorGuide) {
        Text(stringResource(R.string.skin_guide_body), labelBacking, style = MaterialTheme.typography.bodyMedium)
        SkinTemplateAuthor(!disabled, documents.exportAuthorTemplate)
    }
}

private data class SkinPreviewRequest(
    val name: String,
    val metadata: Map<String, String> = emptyMap(),
    val load: suspend (Boolean) -> SkinAssets,
)

@Composable
private fun SkinPreviewDialog(request: SkinPreviewRequest, initialDark: Boolean, close: () -> Unit) {
    var dark by remember(request) { mutableStateOf(initialDark) }
    var assets by remember(request) { mutableStateOf<SkinAssets?>(null) }
    var failure by remember(request) { mutableStateOf<SkinError?>(null) }
    var showMissing by remember(request, dark) { mutableStateOf(false) }
    LaunchedEffect(request, dark) {
        assets = null
        failure = null
        try {
            assets = request.load(dark)
        } catch (error: SkinError) {
            failure = error
        } catch (error: IOException) {
            failure = SkinError("storage", cause = error)
        }
    }
    Dialog(onDismissRequest = close) {
        val artwork = assets?.takeIf { it.dark == dark }
        CompositionLocalProvider(LocalSkinAssets provides (artwork ?: SkinAssets(dark = dark))) {
            RemoteTheme {
                Surface(shape = RoundedCornerShape(24.dp)) {
                    Column(
                        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(request.name, style = MaterialTheme.typography.titleLarge)
                        Text(stringResource(R.string.skin_preview_sample))
                        Column(Modifier.selectableGroup()) {
                            for ((night, label) in listOf(false to R.string.skin_theme_light, true to R.string.skin_theme_dark)) {
                                SkinOption(dark == night, true, { dark = night }) {
                                    SkinRadio(dark == night, true)
                                    Text(stringResource(label), Modifier.padding(start = 4.dp))
                                }
                            }
                        }
                        SkinPackageMetadata(request.metadata, Modifier)
                        val error = failure
                        when {
                            error != null -> Text(skinErrorMessage(error))
                            artwork == null -> Text(stringResource(R.string.skin_working))
                            else -> {
                                val background = skinImage("surfaces/panel")
                                val backed = Modifier.readable(background != null, MaterialTheme.colorScheme.surface)
                                Column(Modifier.fillMaxWidth().skinBackground(background).padding(8.dp)) {
                                    Text(stringResource(R.string.skin_preview_sample_controls), backed)
                                    SkinOutlinedButton(onClick = {}, enabled = false) {
                                        Text(stringResource(R.string.skin_apply))
                                    }
                                }
                                Text(stringResource(
                                    R.string.skin_preview_coverage, artwork.images.size, artwork.transparent,
                                    artwork.missing.size, if (artwork.palette != null) 1 else 0,
                                ))
                            }
                        }
                        TextButton(onClick = close) { Text(stringResource(R.string.close)) }
                        val missing = artwork?.missing.orEmpty()
                        if (missing.isNotEmpty()) {
                            TextButton(onClick = { showMissing = !showMissing }) {
                                Text(stringResource(if (showMissing) R.string.skin_preview_hide_missing
                                    else R.string.skin_preview_show_missing))
                            }
                            if (showMissing) {
                                Text(missing.joinToString("\n"), style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SkinTemplateAuthor(enabled: Boolean, export: (SkinTemplateOptions) -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    var author by rememberSaveable { mutableStateOf("") }
    var version by rememberSaveable { mutableStateOf("") }
    var description by rememberSaveable { mutableStateOf("") }
    var source by rememberSaveable { mutableStateOf("") }
    var platform by rememberSaveable { mutableStateOf("android") }
    var theme by rememberSaveable { mutableStateOf("both") }
    var variant by rememberSaveable { mutableStateOf("basic") }
    SkinField(name, { name = it }, { Text(stringResource(R.string.skin_name)) })
    SkinField(author, { author = it }, { Text(stringResource(R.string.skin_author_field)) })
    SkinField(version, { version = it }, { Text(stringResource(R.string.skin_version_field)) })
    SkinField(description, { description = it }, { Text(stringResource(R.string.skin_description_field)) })
    SkinField(source, { source = it }, { Text(stringResource(R.string.skin_source_field)) })
    TemplateChoices(
        listOf("android" to R.string.skin_template_android, "windows" to R.string.skin_template_windows,
            "dual" to R.string.skin_template_dual), platform, enabled, { platform = it },
    )
    TemplateChoices(
        listOf("light" to R.string.skin_theme_light, "dark" to R.string.skin_theme_dark,
            "both" to R.string.skin_template_both), theme, enabled, { theme = it },
    )
    val variants = buildList {
        add("basic" to R.string.skin_template_basic)
        add("complete" to R.string.skin_template_complete)
        if (BuildConfig.PRIVATE_BUILTIN_SKINS) add("eva08" to R.string.skin_eva08_builtin)
    }
    TemplateChoices(variants, variant, enabled, { variant = it })
    SkinTextButton(
        onClick = {
            val metadata = mapOf("name" to name, "author" to author, "version" to version,
                "description" to description, "source" to source).mapValues { it.value.trim() }.filterValues { it.isNotEmpty() }
            export(SkinTemplateOptions(platform, theme, variant == "complete", variant == "eva08", metadata))
        },
        enabled = enabled,
    ) { Text(stringResource(R.string.skin_template_export_variant)) }
}

@Composable
private fun TemplateChoices(options: List<Pair<String, Int>>, selected: String, enabled: Boolean, pick: (String) -> Unit) {
    Column(Modifier.fillMaxWidth().selectableGroup()) {
        for ((value, label) in options) {
            SkinOption(value == selected, enabled, { pick(value) }) {
                SkinRadio(value == selected, enabled)
                Text(stringResource(label), Modifier.padding(start = 12.dp))
            }
        }
    }
}

@Composable
private fun SkinPackageMetadata(metadata: Map<String, String>, modifier: Modifier) {
    for ((key, label) in listOf(
        "name" to R.string.skin_package_name,
        "author" to R.string.skin_package_author,
        "version" to R.string.skin_package_version,
        "description" to R.string.skin_package_description,
        "source" to R.string.skin_package_source,
    )) {
        val value = metadata[key] ?: continue
        Text(stringResource(label, value), modifier, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun SkinOption(
    selected: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
    content: @Composable () -> Unit,
) {
    val image = skinStateImage("controls/list", if (selected) "selected" else "normal")
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp)
            .selectable(selected, enabled = enabled, role = Role.RadioButton, onClick = onClick)
            .skinBackground(image),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val fill = if (selected) skinColor(SkinColor.Selected, MaterialTheme.colorScheme.surfaceVariant)
        else MaterialTheme.colorScheme.surface
        Row(Modifier.readable(image != null, fill), verticalAlignment = Alignment.CenterVertically) { content() }
    }
}

private suspend fun exportTemplate(context: Context, uri: Uri, encoded: String?) = withContext(Dispatchers.IO) {
    val scratch = if (encoded == null) null else File.createTempFile("skin-author-", ".zip", context.cacheDir)
    try {
        val options = encoded?.let { SkinTemplateOptions.decode(it) }
        if (scratch != null && options != null) {
            scratch.outputStream().use { writeSkinTemplate(context.assets, it, options) }
        }
        val input = scratch?.inputStream() ?: context.assets.open("skin-spec/$ANDROID_SKIN_TEMPLATE")
        input.use {
            val output = context.contentResolver.openOutputStream(uri) ?: throw IOException("No document stream")
            output.use { target -> input.copyTo(target) }
        }
    } finally {
        scratch?.delete()
    }
}
