package com.clickpilot.mobile.skin

import android.content.Context
import android.graphics.Bitmap
import android.net.Uri
import android.provider.OpenableColumns
import com.clickpilot.mobile.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.nio.file.LinkOption
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.Locale
import java.util.UUID
import kotlin.coroutines.AbstractCoroutineContextElement
import kotlin.coroutines.CoroutineContext

internal class SkinCommitGate(val awaitRelease: suspend () -> Unit) :
    AbstractCoroutineContextElement(SkinCommitGate) {
    companion object Key : CoroutineContext.Key<SkinCommitGate>
}

internal const val EVA08_ID = "99c0af46-4756-54c9-82ba-27a46b9b322c"
internal const val EVA08_ASSET = "skin-spec/ButtonPoint-Skin-EVA-08-Android.clickpilotskin"

private const val MAX_SKINS = 32
private const val STORE_BYTES = 512L * 1024 * 1024
private const val MAX_METADATA_BYTES = 1024 * 1024

internal data class SkinInfo(
    val id: String,
    val name: String,
    val revision: String,
    val canRollback: Boolean,
    val metadata: Map<String, String> = emptyMap(),
)

internal class PendingSkin(
    internal val token: String,
    val name: String,
    val revision: String,
    val duplicates: List<SkinInfo>,
    val sameNames: List<SkinInfo>,
    val warnings: List<SkinWarning>,
    val metadata: Map<String, String>,
)

internal data class SkinState(
    val themeMode: SkinThemeMode = SkinThemeMode.SYSTEM,
    val activeId: String? = null,
    val installed: List<SkinInfo> = emptyList(),
    val assets: SkinAssets = SkinAssets(),
    val recoveryError: SkinError? = null,
    val warnings: List<SkinWarning> = emptyList(),
)

private data class Installed(
    val id: String,
    val name: String,
    val current: String,
    val previous: String? = null,
    val metadata: Map<String, String> = emptyMap(),
    val previousMetadata: Map<String, String> = emptyMap(),
) {
    fun info() = SkinInfo(id, name, current, previous != null, metadata)
}

private data class Catalog(
    val themeMode: SkinThemeMode = SkinThemeMode.SYSTEM,
    val activeId: String? = null,
    val installed: List<Installed> = emptyList(),
    val recoveryError: SkinError? = null,
) {
    fun find(id: String) = installed.firstOrNull { it.id == id } ?: throw SkinError("stale_target")
    fun save(entry: Installed): Catalog = copy(
        installed = if (installed.any { it.id == entry.id }) {
            installed.map { if (it.id == entry.id) entry else it }
        } else installed + entry,
    )
}

private data class Staged(val ticket: PendingSkin, val directory: File, val validated: ValidatedSkin)

internal class SkinRepository internal constructor(
    context: Context,
    storageRoot: File = File(context.filesDir, "skins"),
    private val decodeBitmap: (ByteArray, SkinSlot, String, Int) -> Bitmap = ::decodeSkinBitmap,
) {
    private val resolver = context.contentResolver
    private val resources = context.resources
    private val previewCache by lazy { context.cacheDir.canonicalFile }
    private val lock = Mutex()
    private val directory by lazy { storageRoot.canonicalFile }
    private val index by lazy { File(directory, "catalog-v1.json") }
    private val staging by lazy { File(directory, "staging") }
    private val mutableState = MutableStateFlow(SkinState())
    val state: StateFlow<SkinState> = mutableState.asStateFlow()
    private var catalog: Catalog? = null
    private var contract: SkinContract? = null
    private var pending: Staged? = null
    private var darkSystemTheme = false
    private var mayCleanUnreferencedVersions = true

    suspend fun start(systemDark: Boolean) = onIo {
        if (catalog == null) {
            darkSystemTheme = systemDark
            startLocked()
        } else {
            updateSystemTheme(systemDark)
        }
        Unit
    }

    suspend fun setSystemDark(systemDark: Boolean) = onIo {
        startLocked()
        updateSystemTheme(systemDark)
    }

    suspend fun setThemeMode(mode: SkinThemeMode) = onIo {
        val old = startLocked()
        if (old.themeMode != mode) switch(old.copy(themeMode = mode), recoverActive = true)
    }

    suspend fun prepareImport(uri: Uri): PendingSkin = onIo {
        val old = startLocked()
        if (uri.scheme != "content" && uri.scheme != "file") throw SkinError("read")
        val name = documentName(uri)
        val extension = name.substringAfterLast('.', "").lowercase(Locale.ROOT)
        if (extension !in setOf("zip", "clickpilotskin")) throw SkinError("package_type", name)
        clearPending()
        requireDirectory(staging)
        val folder = File(staging, UUID.randomUUID().toString())
        requireDirectory(folder)
        try {
            val source = try {
                resolver.openInputStream(uri)
            } catch (error: java.io.FileNotFoundException) {
                throw SkinError("read", cause = error)
            } ?: throw SkinError("read")
            val validated = source.use { SkinImporter(loadContract()).prepare(it, folder) { ensureActive() } }
            saveRevision(folder, validated)
            val displayName = checkedName(validated.metadata["name"] ?: name.substringBeforeLast('.'))
            val ticket = PendingSkin(
                folder.name, displayName, validated.fingerprint,
                old.installed.filter {
                    it.current == validated.fingerprint && it.metadata == validated.metadata &&
                        hasRevision(revisionDirectory(it), validated)
                }
                    .map(Installed::info),
                old.installed.filter {
                    it.current == validated.fingerprint || canonicalSkinName(it.name) == canonicalSkinName(displayName)
                }.map(Installed::info),
                validated.warnings,
                validated.metadata,
            )
            pending = Staged(ticket, folder, validated)
            ticket
        } catch (error: Throwable) {
            cleanTree(folder)
            throw error
        }
    }

    suspend fun discard(pending: PendingSkin) = onIo {
        if (this@SkinRepository.pending?.ticket?.token == pending.token) clearPending()
    }

    suspend fun previewCandidate(ticket: PendingSkin, dark: Boolean): SkinAssets = onIo {
        val stage = pending?.takeIf { it.ticket.token == ticket.token } ?: throw SkinError("pending_expired")
        loadSnapshot(stage.directory, stage.validated, dark).assets
    }

    suspend fun previewInstalled(id: String?, dark: Boolean): SkinAssets = onIo {
        if (id == null) return@onIo emptyAssets(dark)
        if (id == EVA08_ID) return@onIo prepareEva08(dark, previewCache).assets
        val entry = catalog?.find(id) ?: throw SkinError("stale_target")
        val location = revisionDirectory(entry)
        loadSnapshot(location, loadRevision(location, entry.current), dark).assets
    }

    suspend fun install(pending: PendingSkin, updateId: String? = null): SkinInfo = onIo {
        val old = startLocked()
        val stage = this@SkinRepository.pending?.takeIf { it.ticket.token == pending.token }
            ?: throw SkinError("pending_expired")
        val duplicate = old.installed.firstOrNull {
            it.current == stage.validated.fingerprint && it.metadata == stage.validated.metadata &&
                hasRevision(revisionDirectory(it), stage.validated)
        }
        val existing = updateId?.let(old::find) ?: duplicate
        if (existing != null && existing == duplicate) {
            clearPending()
            return@onIo existing.info()
        }
        if (existing == null && old.installed.size >= MAX_SKINS) throw SkinError("storage_limit")
        val current = Installed(
            existing?.id ?: UUID.randomUUID().toString(),
            existing?.name ?: stage.ticket.name,
            stage.validated.fingerprint,
            existing?.current?.takeUnless { it == stage.validated.fingerprint } ?: existing?.previous,
            stage.validated.metadata,
            if (existing?.current == stage.validated.fingerprint) existing.previousMetadata
            else existing?.metadata.orEmpty(),
        )
        val newCatalog = old.save(current).copy(recoveryError = null)
        val active = old.activeId == current.id
        val target = File(File(directory, current.id), current.current)
        val usable = hasRevision(target, stage.validated)
        val prepared = if (active && (existing?.current != current.current || !usable)) {
            loadSnapshot(stage.directory, stage.validated, effectiveDark(old))
        } else null
        ensureActive()
        val home = File(directory, current.id)
        if (!usable) {
            if (retainedBytes(newCatalog, stage.directory, target) > STORE_BYTES) throw SkinError("storage_limit")
            requireDirectory(home)
            moveValidatedRevision(stage.directory, target)
        }
        // The immutable revision must exist before any catalog readers can see it.
        // A failed catalog commit leaves old pointers intact. Startup discards unreachable versions.
        try {
            commit(newCatalog, prepared)
        } catch (error: Throwable) {
            // A moved staging directory cannot be retried under the original ticket.
            if (!stage.directory.isDirectory) clearPending()
            throw error
        }
        clearPending()
        cleanVersions(newCatalog)
        current.info()
    }

    suspend fun select(id: String?) = onIo {
        val old = startLocked()
        if (id != null && id != EVA08_ID) old.find(id)
        if (old.activeId != id || old.recoveryError != null) {
            switch(old.copy(activeId = id, recoveryError = null))
        }
    }

    suspend fun rollback(id: String) = onIo {
        val old = startLocked()
        val selected = old.find(id)
        val previous = selected.previous ?: throw SkinError("no_rollback")
        val reverted = selected.copy(
            current = previous,
            previous = selected.current,
            metadata = selected.previousMetadata,
            previousMetadata = selected.metadata,
        )
        val next = old.save(reverted).copy(recoveryError = null)
        if (old.activeId == id) {
            switch(next)
        } else {
            loadRevision(revisionDirectory(reverted), previous)
            commit(next, null)
        }
    }

    suspend fun remove(id: String) = onIo {
        val old = startLocked()
        val skin = old.find(id)
        if (old.activeId == skin.id) throw SkinError("active_delete")
        val next = old.copy(installed = old.installed.filterNot { it.id == id })
        commit(next, null)
        if (!cleanTree(File(directory, id))) throw SkinError("storage")
    }

    suspend fun rename(id: String, name: String) = onIo {
        val old = startLocked()
        val updated = old.find(id).copy(name = checkedName(name))
        commit(old.save(updated), null)
    }

    private suspend fun startLocked(): Catalog {
        catalog?.let { return it }
        val loaded = try {
            readCatalog()
        } catch (error: Exception) {
            mayCleanUnreferencedVersions = false
            Catalog(recoveryError = error as? SkinError ?: SkinError("storage", cause = error))
        }
        val effective = try {
            val prepared = prepareSnapshot(loaded)
            publish(loaded, prepared)
            loaded
        } catch (error: SkinError) {
            val recovered = loaded.copy(activeId = null, recoveryError = error)
            recover(recovered)
            recovered
        }
        // Initialization is serialized. Any staging or unreachable revision belongs to an old process.
        cleanTree(staging)
        cleanVersions(effective)
        return effective
    }

    private suspend fun updateSystemTheme(systemDark: Boolean) {
        if (systemDark == darkSystemTheme) return
        val old = startLocked()
        val previous = darkSystemTheme
        darkSystemTheme = systemDark
        if (old.themeMode == SkinThemeMode.SYSTEM) {
            try {
                switch(old, recoverActive = true)
            } catch (error: Exception) {
                darkSystemTheme = previous
                throw error
            }
        }
    }

    private suspend fun switch(next: Catalog, recoverActive: Boolean = false) {
        val prepared = try {
            prepareSnapshot(next)
        } catch (error: SkinError) {
            if (!recoverActive) throw error
            recover(next.copy(activeId = null, recoveryError = error))
            return
        }
        commit(next, prepared)
    }

    private suspend fun recover(recovered: Catalog) {
        val prepared = PreparedSnapshot(emptyAssets(effectiveDark(recovered)))
        try {
            commit(recovered, prepared)
        } catch (error: SkinError) {
            publish(recovered, prepared)
        }
    }

    private fun effectiveDark(candidate: Catalog): Boolean = when (candidate.themeMode) {
        SkinThemeMode.SYSTEM -> darkSystemTheme
        SkinThemeMode.DARK -> true
        SkinThemeMode.LIGHT -> false
    }

    private fun loadContract(): SkinContract {
        return contract ?: try {
            SkinContract.load(resources.assets).also { contract = it }
        } catch (error: Exception) {
            throw SkinError("registry", cause = error)
        }
    }

    private data class PreparedSnapshot(val assets: SkinAssets, val warnings: List<SkinWarning> = emptyList())

    private suspend fun prepareSnapshot(candidate: Catalog): PreparedSnapshot {
        val dark = effectiveDark(candidate)
        val id = candidate.activeId ?: return PreparedSnapshot(emptyAssets(dark))
        if (id == EVA08_ID) return prepareEva08(dark)
        val entry = candidate.find(id)
        val location = revisionDirectory(entry)
        return loadSnapshot(location, loadRevision(location, entry.current), dark)
    }

    private suspend fun prepareEva08(dark: Boolean, temporaryRoot: File = staging): PreparedSnapshot {
        if (!BuildConfig.PRIVATE_BUILTIN_SKINS) throw SkinError("storage")
        // Built-in artwork comes from the APK on selection or restart. The
        // catalog stores only its selection, so import capacity and revisions stay independent.
        requireDirectory(temporaryRoot)
        val folder = File(temporaryRoot, "eva08-" + UUID.randomUUID())
        requireDirectory(folder)
        try {
            val context = currentCoroutineContext()
            val revision = resources.assets.open(EVA08_ASSET).use {
                SkinImporter(loadContract()).prepare(it, folder) { context.ensureActive() }
            }
            return loadSnapshot(folder, revision, dark)
        } catch (error: IOException) {
            throw SkinError("storage", cause = error)
        } finally {
            cleanTree(folder)
        }
    }

    private fun emptyAssets(dark: Boolean) = SkinAssets(
        generation = state.value.assets.generation + 1,
        dark = dark,
    )

    private suspend fun loadSnapshot(location: File, revision: ValidatedSkin, dark: Boolean): PreparedSnapshot {
        val context = currentCoroutineContext()
        val contract = loadContract()
        val prefix = if (dark) "dark/" else "light/"
        val images = linkedMapOf<String, SkinBitmap>()
        val missing = mutableListOf<String>()
        var transparent = 0
        var palette: List<Int>? = null
        try {
            for ((path, slot) in contract.slots) {
                context.ensureActive()
                val key = prefix + path
                val hash = revision.resources[key]
                if (hash == null) {
                    if (slot.scaleMode != "palette") missing += key
                    continue
                }
                val bytes = readResource(location, key)
                if (sha256(bytes) != hash) throw SkinError("png", key)
                // mdpi/hdpi displays retain 2x artwork. Asset validation always uses original pixels.
                val sample = if (resources.displayMetrics.densityDpi <= 240 &&
                    slot.scaleMode != "palette" && slot.sourceSize.all { it % 2 == 0 } &&
                    slot.sourceSlice.all { it % 2 == 0 }
                ) 2 else 1
                val bitmap = decodeBitmap(bytes, slot, key, sample)
                if (slot.scaleMode == "palette") {
                    try {
                        palette = contract.validatePalette(bitmap, key)
                    } finally {
                        bitmap.recycle()
                    }
                } else {
                    val decodedSlot = if (sample == 1) slot else slot.copy(
                        sourceSize = listOf(bitmap.width, bitmap.height),
                        sourceSlice = slot.sourceSlice.map { it / sample },
                    )
                    if (bitmap.hasVisiblePixels()) {
                        images[slot.id] = SkinBitmap(bitmap, decodedSlot)
                    } else {
                        transparent++
                        bitmap.recycle()
                    }
                }
            }
            context.ensureActive()
        } catch (error: Throwable) {
            images.values.forEach { it.bitmap.recycle() }
            if (error is IOException) throw SkinError("storage", cause = error)
            throw error
        }
        return PreparedSnapshot(
            emptyAssets(dark).copy(images = images.toMap(), palette = palette,
                missing = missing.toList(), transparent = transparent),
            revision.warnings,
        )
    }

    private fun readResource(location: File, name: String): ByteArray {
        val source = File(location, name)
        if (!source.isFile || source.canonicalPath != source.absolutePath) throw SkinError("png", name)
        val maximum = loadContract().budgets.pngBytes + 13L
        return boundedFile(source, maximum, name)
    }

    private fun revisionDirectory(skin: Installed) = File(File(directory, skin.id), skin.current)

    private fun hasRevision(location: File, expected: ValidatedSkin): Boolean = try {
        val stored = loadRevision(location, expected.fingerprint)
        stored.resources == expected.resources && stored.resources.all { (path, hash) ->
            sha256(readResource(location, path)) == hash
        }
    } catch (_: SkinError) {
        false
    } catch (_: IOException) {
        false
    }

    private fun moveValidatedRevision(prepared: File, target: File) {
        // A same-fingerprint update can repair damaged files at an explicitly chosen UUID.
        // An active renderer already has decoded memory and never reads this directory.
        val old = if (Files.exists(target.toPath(), LinkOption.NOFOLLOW_LINKS)) {
            File(staging, "damaged-${UUID.randomUUID()}").also {
                Files.move(target.toPath(), it.toPath(), StandardCopyOption.ATOMIC_MOVE)
            }
        } else null
        try {
            Files.move(prepared.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE)
        } catch (error: IOException) {
            if (old != null) {
                try {
                    Files.move(old.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE)
                } catch (restoreError: IOException) {
                    error.addSuppressed(restoreError)
                }
            }
            throw error
        }
        if (old != null) cleanTree(old)
    }

    private suspend fun commit(next: Catalog, prepared: PreparedSnapshot?) {
        try {
            requireDirectory(directory)
            val draft = File(directory, "catalog-v1.json.new")
            if (Files.isSymbolicLink(draft.toPath()) || draft.isDirectory) throw SkinError("storage")
            val bytes = encodeCatalog(next).toString().toByteArray(Charsets.UTF_8)
            try {
                draft.outputStream().use { output ->
                    output.write(bytes)
                    output.fd.sync()
                }
                // Input can start while the snapshot is decoded or the draft is synced.
                // Wait before the durable rename and keep cancellation able to remove the draft.
                val context = currentCoroutineContext()
                context[SkinCommitGate]?.awaitRelease?.invoke()
                context.ensureActive()
                Files.move(draft.toPath(), index.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            } finally {
                draft.delete()
            }
        } catch (error: IOException) {
            throw SkinError("storage", cause = error)
        }
        publish(next, prepared)
    }

    private fun publish(catalog: Catalog, prepared: PreparedSnapshot?) {
        this.catalog = catalog
        mutableState.value = SkinState(
            themeMode = catalog.themeMode,
            activeId = catalog.activeId,
            installed = catalog.installed.map(Installed::info),
            assets = prepared?.assets ?: state.value.assets,
            recoveryError = catalog.recoveryError,
            warnings = prepared?.warnings ?: state.value.warnings,
        )
    }

    private fun readCatalog(): Catalog {
        if (!index.exists()) return Catalog()
        if (!index.isFile || index.canonicalFile != index) throw SkinError("storage")
        return index.inputStream().use {
            val length = it.channel.size()
            if (length !in 1..MAX_METADATA_BYTES.toLong()) throw SkinError("storage")
            val bytes = ByteArray(length.toInt())
            java.io.DataInputStream(it).readFully(bytes)
            if (it.read() != -1) throw SkinError("storage")
            val parsed = JSONObject(decodeUtf8(bytes))
            if (parsed.getInt("schema") != 1) throw SkinError("storage")
            val mode = SkinThemeMode.valueOf(parsed.getString("themeMode"))
            val entries = parsed.getJSONArray("installed")
            if (entries.length() > MAX_SKINS) throw SkinError("storage")
            val all = (0 until entries.length()).map { row ->
                val entry = entries.getJSONObject(row)
                val id = entry.getString("id")
                val current = entry.getString("current")
                val previous = if (entry.isNull("previous")) null else entry.getString("previous")
                if (id == EVA08_ID || id != UUID.fromString(id).toString() || !validDigest(current) ||
                    (previous != null && (!validDigest(previous) || previous == current))
                ) throw SkinError("storage")
                val metadata = entry.skinMetadata("metadata")
                val previousMetadata = entry.skinMetadata("previousMetadata")
                if (previous == null && previousMetadata.isNotEmpty()) throw SkinError("storage")
                Installed(id, checkedName(entry.getString("name")), current, previous, metadata, previousMetadata)
            }
            if (all.map { entry -> entry.id }.distinct().size != all.size) throw SkinError("storage")
            val id = if (parsed.isNull("active")) null else parsed.getString("active")
            val recovery = parsed.optJSONObject("recovery")?.let { objectValue ->
                SkinError(
                    objectValue.getString("code"), objectValue.optionalString("path"),
                    objectValue.optionalString("actual"), objectValue.optionalString("expected"),
                )
            }
            Catalog(mode, id, all, recovery)
        }
    }

    private fun encodeCatalog(value: Catalog): JSONObject = JSONObject().apply {
        put("schema", 1)
        put("themeMode", value.themeMode.name)
        put("active", value.activeId ?: JSONObject.NULL)
        put("installed", JSONArray(value.installed.map { skin ->
            JSONObject().apply {
                put("id", skin.id)
                put("name", skin.name)
                put("current", skin.current)
                put("previous", skin.previous ?: JSONObject.NULL)
                if (skin.metadata.isNotEmpty()) put("metadata", JSONObject(skin.metadata))
                if (skin.previousMetadata.isNotEmpty()) put("previousMetadata", JSONObject(skin.previousMetadata))
            }
        }))
        put("recovery", value.recoveryError?.let { error ->
            JSONObject().apply {
                put("code", error.code)
                put("path", error.path)
                put("actual", error.actual)
                put("expected", error.expected)
            }
        } ?: JSONObject.NULL)
    }

    private fun saveRevision(location: File, revision: ValidatedSkin) {
        val value = JSONObject().apply {
            put("version", revision.fingerprint)
            put("resources", JSONObject(revision.resources))
            put("warnings", JSONArray(revision.warnings.map {
                JSONObject().put("code", it.code).put("path", it.path)
            }))
        }
        File(location, "revision.json").outputStream().use {
            it.write(value.toString().toByteArray(Charsets.UTF_8))
            it.fd.sync()
        }
    }

    private fun loadRevision(location: File, version: String): ValidatedSkin = try {
        val metadata = File(location, "revision.json")
        if (!metadata.isFile || metadata.canonicalPath != metadata.absolutePath) throw SkinError("storage")
        val text = decodeUtf8(boundedFile(metadata, MAX_METADATA_BYTES.toLong(), "revision.json"))
        val data = JSONObject(text)
        if (data.getString("version") != version) throw SkinError("storage")
        val valid = loadContract().slots
        val resources = data.getJSONObject("resources")
        if (resources.length() !in 1..valid.size * 2) throw SkinError("storage")
        val hashes = resources.keys().asSequence().associateWith { path ->
            if (path.substringBefore('/') !in setOf("light", "dark") ||
                path.substringAfter('/') !in valid || !validDigest(resources.getString(path))
            ) throw SkinError("storage")
            resources.getString(path)
        }
        val warnings = data.getJSONArray("warnings")
        if (warnings.length() > valid.size * 2) throw SkinError("storage")
        ValidatedSkin(
            version,
            hashes,
            (0 until warnings.length()).map { index ->
                val warning = warnings.getJSONObject(index)
                SkinWarning(warning.getString("code"), warning.getString("path"))
            },
        )
    } catch (error: SkinError) {
        throw error
    } catch (error: Exception) {
        throw SkinError("storage", cause = error)
    }

    private fun cleanVersions(value: Catalog) {
        if (!mayCleanUnreferencedVersions) return
        val keep = value.installed.associate { it.id to setOfNotNull(it.current, it.previous) }
        for (home in directory.listFiles().orEmpty()) {
            if (home.name == "staging" || !isUuid(home.name)) continue
            val versions = keep[home.name]
            if (versions == null) {
                cleanTree(home)
            } else if (!Files.isSymbolicLink(home.toPath())) {
                home.listFiles()?.filter { validDigest(it.name) && it.name !in versions }?.forEach(::cleanTree)
            }
        }
    }

    private fun retainedBytes(value: Catalog, next: File, replacing: File): Long {
        var total = 0L
        for (skin in value.installed) {
            for (revision in setOfNotNull(skin.current, skin.previous)) {
                val folder = File(File(directory, skin.id), revision)
                if (folder != replacing && folder.exists() && !Files.isSymbolicLink(folder.toPath())) {
                    total += folder.walkTopDown().filter { it.isFile }.sumOf { it.length() }
                }
            }
        }
        return total + next.walkTopDown().filter { it.isFile }.sumOf { it.length() }
    }

    private fun clearPending() {
        pending?.let { cleanTree(it.directory) }
        pending = null
    }

    private fun documentName(uri: Uri): String {
        if (uri.scheme == "file") return uri.path?.let { File(it).name } ?: throw SkinError("read")
        val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
            ?.use { if (it.moveToFirst()) it.getString(0) else null }
        return name?.takeIf { it.isNotBlank() } ?: "skin.zip"
    }

    private suspend fun <T> onIo(work: suspend kotlinx.coroutines.CoroutineScope.() -> T): T =
        withContext(Dispatchers.IO) {
            lock.withLock {
                ensureActive()
                try {
                    work()
                } catch (error: IOException) {
                    throw SkinError("storage", cause = error)
                } catch (error: SecurityException) {
                    throw SkinError("read", cause = error)
                }
            }
        }

    companion object {
        @Volatile private var singleton: SkinRepository? = null
        fun get(context: Context): SkinRepository = singleton ?: synchronized(this) {
            singleton ?: SkinRepository(context.applicationContext).also { singleton = it }
        }
    }
}

private fun JSONObject.skinMetadata(key: String): Map<String, String> {
    if (!has(key)) return emptyMap()
    val fields = getJSONObject(key)
    return checkedSkinMetadata(fields.keys().asSequence().associateWith(fields::get), "storage")
}

private val digestPattern = Regex("[0-9a-f]{64}")

private fun validDigest(value: String) = digestPattern.matches(value)

private fun isUuid(value: String): Boolean = try {
    UUID.fromString(value).toString() == value
} catch (_: IllegalArgumentException) {
    false
}

private fun checkedName(name: String): String {
    val value = name.trim()
    if (value.isEmpty() || value.codePointCount(0, value.length) > 128 || value.codePoints().anyMatch(::prohibitedCharacter)
    ) throw SkinError("name")
    return value
}

private fun android.graphics.Bitmap.hasVisiblePixels(): Boolean {
    if (!hasAlpha()) return true
    val pixels = IntArray(width)
    for (row in 0 until height) {
        getPixels(pixels, 0, width, 0, row, width, 1)
        if (pixels.any { it ushr 24 != 0 }) return true
    }
    return false
}

private fun JSONObject.optionalString(name: String): String? = if (isNull(name)) null else getString(name)

private fun cleanTree(file: File): Boolean {
    // No archive path can reach this tree walker. Never follow a local symbolic link either.
    if (!Files.isSymbolicLink(file.toPath()) && file.isDirectory) {
        for (child in file.listFiles() ?: return false) if (!cleanTree(child)) return false
    }
    return file.delete() || !file.exists()
}

private fun boundedFile(file: File, maximum: Long, name: String): ByteArray = file.inputStream().use {
    val size = it.channel.size()
    if (size !in 1..maximum) throw SkinError("storage", name)
    val bytes = ByteArray(size.toInt())
    java.io.DataInputStream(it).readFully(bytes)
    if (it.read() != -1) throw SkinError("storage", name)
    bytes
}
