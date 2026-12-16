package com.clickpilot.mobile.skin

import android.content.ContentProvider
import android.content.ContentValues
import android.content.pm.ProviderInfo
import android.database.Cursor
import android.database.MatrixCursor
import android.graphics.Bitmap
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import com.clickpilot.mobile.BuildConfig
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowContentResolver
import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.io.File
import java.util.zip.CRC32
import java.util.zip.DeflaterOutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [32])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class SkinImporterTest {
    @get:Rule val temp = TemporaryFolder()

    private val application get() = RuntimeEnvironment.getApplication()
    private val contract by lazy { SkinContract.load(application.assets) }
    private val importer by lazy { SkinImporter(contract) }
    private val manifest = """
        {"format":"clickpilot-skin","formatVersion":1,"assetContract":{"windows":91,"android":1},"templateRevision":1}
    """.trimIndent().toByteArray()
    private val arrowPath = "android/light/direction/arrow-up.png"

    @Test fun sharedEva08PackagePreservesBuiltInAndroidRevision() {
        assumeTrue("private sample artwork", BuildConfig.PRIVATE_BUILTIN_SKINS)
        val dualFile = File(requireNotNull(System.getProperty("clickpilot.skin.dualEva08")))
        val dual = dualFile.inputStream().use { importer.prepare(it, temp.newFolder()) }
        val standalone = application.assets.open(EVA08_ASSET).use { importer.prepare(it, temp.newFolder()) }
        assertEquals(standalone, dual)
        assertEquals(34, dual.resources.size)
    }

    @Test fun authorTemplateFiltersThemesAndRetainsPlainMetadata() {
        val requested = SkinTemplateOptions("dual", "dark", false, false, mapOf("name" to "My skin"))
        val options = SkinTemplateOptions.decode(requested.encode())
        assertEquals(requested, options)
        val bytes = ByteArrayOutputStream()
        writeSkinTemplate(application.assets, bytes, options)
        val result = prepare(bytes.toByteArray())
        assertEquals(4, result.resources.size)
        assertTrue(result.resources.keys.all { it.startsWith("dark/") })
        assertEquals(options.metadata, result.metadata)
    }

    @Test fun eva08AuthoringKeepsTheChosenPlatformAndThemes() {
        assumeTrue("private sample artwork", BuildConfig.PRIVATE_BUILTIN_SKINS)
        for (platform in listOf("android", "windows", "dual")) {
            for (theme in listOf("light", "dark", "both")) {
                val bytes = ByteArrayOutputStream()
                writeSkinTemplate(application.assets, bytes,
                    SkinTemplateOptions(platform, theme, complete = true, example = true, metadata = emptyMap()))
                val data = bytes.toByteArray()
                val names = mutableListOf<String>()
                var manifest: JSONObject? = null
                ZipInputStream(data.inputStream()).use { archive ->
                    while (true) {
                        val entry = archive.nextEntry ?: break
                        names += entry.name
                        if (entry.name == "skin.json") manifest = JSONObject(archive.readBytes().decodeToString())
                    }
                }
                val windows = platform != "android"
                val android = platform != "windows"
                assertEquals(windows, checkNotNull(manifest).has("appearance"))
                assertEquals(windows, names.any { it.startsWith("windows/") })
                assertEquals(android, names.any { it.startsWith("android/") })
                if (android) {
                    val supported = if (theme == "both") setOf("light", "dark") else setOf(theme)
                    val result = prepare(data)
                    assertEquals(supported, result.resources.keys.map { it.substringBefore('/') }.toSet())
                    assertEquals(17 * supported.size, result.resources.size)
                }
            }
        }
    }

    @Test fun previewReadsCandidateBuiltInAndInstalledWithoutPublishing() = runBlocking {
        val archive = temp.newFile("preview.clickpilotskin")
        val root = temp.newFolder()
        val repository = SkinRepository(application, root)
        repository.start(false)
        archive.writeBytes(zip("skin.json" to manifest,
            arrowPath to rgbaPng(96, 96, 0xffa5b6c7.toInt())))
        val ticket = repository.prepareImport(Uri.fromFile(archive))
        fun files() = root.walkTopDown().filter { it.isFile }.associate {
            it.relativeTo(root).invariantSeparatorsPath to (it.readBytes().contentHashCode() to it.lastModified())
        }
        val before = files()
        val state = repository.state.value
        val candidate = repository.previewCandidate(ticket, false)
        assertEquals(1, candidate.images.size)
        assertTrue(repository.previewCandidate(ticket, true).images.isEmpty())
        if (BuildConfig.PRIVATE_BUILTIN_SKINS) {
            assertTrue(repository.previewInstalled(EVA08_ID, true).images.isNotEmpty())
        }
        assertEquals(before, files())
        assertEquals(state, repository.state.value)

        val item = repository.install(ticket)
        val installed = files()
        val installedState = repository.state.value
        assertEquals(candidate.images.keys, repository.previewInstalled(item.id, false).images.keys)
        assertTrue(repository.previewInstalled(item.id, true).images.isEmpty())
        assertEquals(installed, files())
        assertEquals(installedState, repository.state.value)
        assertNull(installedState.activeId)
    }

    @Test fun canceledPreviewStopsAfterItsCurrentBitmapAndReleasesIt() = runBlocking {
        assumeTrue("private sample artwork", BuildConfig.PRIVATE_BUILTIN_SKINS)
        val decoded = mutableListOf<Bitmap>()
        lateinit var cancelPreview: () -> Unit
        val root = temp.newFolder()
        val repository = SkinRepository(application, root) { bytes, slot, path, sample ->
            decodeSkinBitmap(bytes, slot, path, sample).also {
                decoded.add(it)
                if (decoded.size == 1) cancelPreview()
            }
        }
        val before = repository.state.value
        val preview = launch(start = CoroutineStart.LAZY) {
            repository.previewInstalled(EVA08_ID, false)
        }
        cancelPreview = { preview.cancel() }
        preview.start()
        preview.join()
        assertTrue(preview.isCancelled)
        assertEquals(1, decoded.size)
        assertTrue(decoded.single().isRecycled)
        assertEquals(before, repository.state.value)
        repository.start(false)
        assertNull(repository.state.value.activeId)
    }

    @Test fun thirtyDistinctRevisionsRetainOnlyCurrentAndRollbackAcrossRestart() = runBlocking {
        val directory = temp.newFolder()
        val archive = temp.newFile("generation.zip")
        val repository = SkinRepository(application, directory)
        repository.start(false)
        val revisions = mutableListOf<String>()
        var id: String? = null
        repeat(30) { revision ->
            val png = rgbaPng(96, 96, 0xff334400.toInt() + revision)
            archive.writeBytes(zip("skin.json" to manifest, arrowPath to png))
            val item = repository.install(repository.prepareImport(Uri.fromFile(archive)), id)
            if (id == null) repository.select(item.id)
            assertEquals(id ?: item.id, item.id)
            id = item.id
            revisions.add(item.revision)
            val stored = File(directory, item.id).listFiles().orEmpty().filter(File::isDirectory)
            assertEquals(revisions.takeLast(2).toSet(), stored.map(File::getName).toSet())
            assertTrue(File(directory, "staging").listFiles().orEmpty().isEmpty())
        }
        assertEquals(30, revisions.distinct().size)
        val installed = checkNotNull(id)
        val restarted = SkinRepository(application, directory)
        restarted.start(false)
        assertEquals(installed, restarted.state.value.activeId)
        assertEquals(revisions.last(), restarted.state.value.installed.single().revision)
        restarted.rollback(installed)
        assertEquals(revisions[28], restarted.state.value.installed.single().revision)
        restarted.select(null)
        restarted.remove(installed)
        assertFalse(File(directory, installed).exists())
        assertTrue(restarted.state.value.installed.isEmpty())
    }

    @Test fun metadataUpdateKeepsRevisionAndLocalName() = runBlocking {
        val archive = temp.newFile("author.clickpilotskin")
        val root = temp.newFolder()
        val repository = SkinRepository(application, root)
        val uri = Uri.fromFile(archive)
        val png = rgbaPng(96, 96, 0xffa5b6c7.toInt())
        fun packageWith(metadata: String, artwork: ByteArray = png) {
            val json = manifest.toString(Charsets.UTF_8).dropLast(1) + ",\"metadata\":$metadata}"
            archive.writeBytes(zip("skin.json" to json.toByteArray(), arrowPath to artwork))
        }

        packageWith("""{"name":"Juniper","author":"Studio","version":"1"}""")
        val installed = repository.install(repository.prepareImport(uri))
        assertEquals("Juniper", installed.name)
        repository.rename(installed.id, "My Juniper")
        packageWith("""{"name":"Juniper","author":"Studio","version":"2"}""")
        val update = repository.prepareImport(uri)
        assertEquals(installed.revision, update.revision)
        assertTrue(update.duplicates.isEmpty())
        assertEquals(installed.id, update.sameNames.single().id)
        repository.install(update, installed.id)
        val restarted = SkinRepository(application, root)
        restarted.start(false)
        val record = restarted.state.value.installed.single()
        assertEquals("My Juniper", record.name)
        assertEquals("2", record.metadata["version"])
        assertEquals(installed.revision, record.revision)
        assertFalse(record.canRollback)

        packageWith("""{"name":"Juniper","author":"Studio","version":"3"}""",
            rgbaPng(96, 96, 0xff10baac.toInt()))
        val newer = restarted.install(restarted.prepareImport(uri), installed.id)
        assertNotEquals(installed.revision, newer.revision)
        restarted.select(installed.id)
        restarted.rollback(installed.id)
        val rollback = SkinRepository(application, root)
        rollback.start(false)
        val older = rollback.state.value.installed.single()
        assertEquals(installed.revision, older.revision)
        assertEquals("2", older.metadata["version"])
        assertEquals("My Juniper", older.name)
        rollback.rollback(installed.id)
        assertEquals("3", rollback.state.value.installed.single().metadata["version"])

        packageWith("""{"name":"<b>Juniper</b>"}""")
        try {
            repository.prepareImport(uri)
            fail("Markup in metadata must be rejected")
        } catch (error: SkinError) {
            assertEquals("manifest", error.code)
        }
    }

    @Test fun sharedArchiveFixturesMatchCanonicalContract() {
        val fixtures = File(requireNotNull(System.getProperty("clickpilot.skin.fixtures")))
        val index = JSONArray(File(fixtures, "index.json").readText())
        assertTrue("Fixture index must cover more than a smoke test", index.length() > 15)
        for (i in 0 until index.length()) {
            val test = index.getJSONObject(i)
            val name = test.getString("file")
            val want = test.getString("android")
            val folder = temp.newFolder()
            val result = try {
                File(fixtures, name).inputStream().use { importer.prepare(it, folder) }
                "ok"
            } catch (error: SkinError) {
                commonCode(error.code)
            }
            assertEquals(name, want, result)
            assertFalse("Archive input staging file leaked for $name", File(folder, "package.tmp").exists())
        }
    }

    @Test fun packageFingerprintIgnoresArchiveOrderWrapperAndOtherPlatforms() {
        val png = rgbaPng(96, 96, 0xffa5b6c7.toInt())
        val base = prepare(zip("skin.json" to manifest, arrowPath to png))
        val reordered = prepare(zip(
            "wrapper/" to byteArrayOf(),
            "wrapper/${arrowPath.uppercase()}" to png,
            "wrapper/windows/light/surfaces/window-bg.png" to byteArrayOf(1, 2, 3),
            "__MACOSX/misc" to byteArrayOf(2),
            "wrapper/skin.json" to manifest,
            "wrapper/README.txt" to byteArrayOf(16),
        ))
        assertEquals(base.fingerprint, reordered.fingerprint)
        val expected = sha256(
            "clickpilot-skin-v1\nandroid\n1\nlight/direction/arrow-up.png\t${sha256(png)}\n".toByteArray(),
        )
        assertEquals(expected, base.fingerprint)
        assertEquals(setOf("light/direction/arrow-up.png"), reordered.resources.keys)
    }

    @Test fun indexedTransparencySurvivesArgbDecode() {
        val colors = byteArrayOf(-1, 0, 0, 0, -1, 0)
        val rows = png(
            96, 96, 1, 3, 12,
            ByteArray(12) { 0b01010101 },
            listOf("PLTE" to colors, "tRNS" to byteArrayOf(0, -1)),
        )
        val folder = temp.newFolder()
        val validated = importer.prepare(
            zip("skin.json" to manifest, arrowPath to rows).inputStream(), folder,
        )
        val key = validated.resources.keys.single()
        val slot = contract.slots.getValue("direction/arrow-up.png")
        val normalized = File(folder, key).readBytes()
        assertEquals(validated.resources.getValue(key), sha256(normalized))
        val bitmap = decodeSkinBitmap(normalized, slot, key)
        try {
            assertEquals(0, bitmap.getPixel(0, 0) ushr 24)
            assertEquals(0xff00ff00.toInt(), bitmap.getPixel(1, 0))
        } finally {
            bitmap.recycle()
        }
    }

    @Test fun appliesOnlySupportedStatesAndProvidesWarnings() {
        val pressed = "android/light/controls/key-pressed.png"
        val png = rgbaPng(256, 208, 0xff0000ff.toInt())
        val simple = prepare(zip("skin.json" to manifest, arrowPath to rgbaPng(96, 96)))
        assertRejected("no_assets", zip("skin.json" to manifest, pressed to png))
        val partial = prepare(zip(
            "skin.json" to manifest, arrowPath to rgbaPng(96, 96), pressed to png,
        ))
        assertEquals(simple.fingerprint, partial.fingerprint)
        assertEquals(listOf(SkinWarning("orphan_state", "light/controls/key-pressed.png")), partial.warnings)
        assertRejected("dimensions", zip(
            "skin.json" to manifest, arrowPath to rgbaPng(96, 96), pressed to rgbaPng(97, 96),
        ))
        val complete = prepare(zip(
            "skin.json" to manifest, "android/light/controls/key-normal.png" to png, pressed to png,
        ))
        assertEquals(2, complete.resources.size)
        assertTrue(complete.warnings.isEmpty())
    }

    @Test fun rejectsMalformedImageAndInvalidPalette() {
        val palettePath = "android/light/palette.png"
        val white = 0xffffffff.toInt()
        val black = 0xff000000.toInt()
        val values = listOf(white, white, white, black, black, black, black, white, white, black, black,
            white, white, white, black, black)
        val palette = palettePng(values)
        assertTrue(prepare(zip("skin.json" to manifest, palettePath to palette)).resources.isNotEmpty())
        assertRejected("palette_contrast", zip("skin.json" to manifest, palettePath to palettePng(List(16) { white })))
        assertRejected("palette_solid", zip(
            "skin.json" to manifest, palettePath to palettePng(values.toMutableList().apply { this[5] = 0 }),
        ))
        assertRejected("crc", zip(
            "skin.json" to manifest, arrowPath to rgbaPng(96, 96).apply { this[lastIndex] = 0 },
        ))
        assertRejected("animated_png", zip(
            "skin.json" to manifest,
            arrowPath to png(96, 96, 8, 6, 384, ByteArray(384), listOf("acTL" to ByteArray(8))),
        ))
    }

    @Test fun strictManifestRejectsCoercionsAndRepeatedKeys() {
        val arrow = arrowPath to rgbaPng(96, 96)
        val original = manifest.decodeToString()
        for (malformed in listOf(
            original.replace("formatVersion\":1", "formatVersion\":\"1\""),
            original.replace("formatVersion\":1", "formatVersion\":1.0"),
            original.replace("formatVersion\":1", "formatVersion\":1,\"formatVersion\":1"),
            original.replace("templateRevision\":1", "templateRevision\":true"),
            original + "\n{}",
        )) {
            assertRejected("manifest", zip("skin.json" to malformed.toByteArray(), arrow))
        }
        assertRejected("contract_version", zip(
            "skin.json" to original.replace("\"android\":1", "\"android\":2").toByteArray(), arrow,
        ))
        assertRejected("format_version", zip(
            "skin.json" to original.replace("\"formatVersion\":1", "\"formatVersion\":2").toByteArray(), arrow,
        ))
    }

    @Test fun officialAndroidTemplateCoversEveryPublicSlotForBothThemes() {
        val path = "skin-spec/ButtonPoint-Skin-Template-Android.zip"
        val folder = temp.newFolder()
        val packageResult = application.assets.open(path).use { importer.prepare(it, folder) }
        val allExpected = listOf("light", "dark").flatMap { theme -> contract.slots.keys.filterNot { it == "palette.png" }.map { "$theme/$it" } }
        assertEquals(allExpected.toSet(), packageResult.resources.keys)
        assertTrue(packageResult.warnings.isEmpty())
    }

    @Test fun untouchedOfficialTemplateKeepsTheBuiltInDrawing() = runBlocking {
        val store = SkinRepository(application, temp.newFolder())
        store.start(systemDark = false)
        val file = temp.newFile("Android.zip")
        application.assets.open("skin-spec/ButtonPoint-Skin-Template-Android.zip").use { input ->
            file.outputStream().use { output -> input.copyTo(output) }
        }
        val installed = store.install(store.prepareImport(Uri.fromFile(file)))
        store.select(installed.id)
        val light = store.state.value.assets
        assertTrue(light.images.isEmpty() && light.missing.isEmpty())
        assertNull(light.palette)
        store.setThemeMode(SkinThemeMode.DARK)
        val dark = store.state.value.assets
        assertTrue(dark.dark && dark.images.isEmpty() && dark.missing.isEmpty())
        assertNull(dark.palette)
        assertNotEquals(light.generation, dark.generation)
    }

    @Test
    @Config(sdk = [32], qualifiers = "xxxhdpi")
    fun completeFixtureMeasuresTwoDecodedHighDensityThemes() = runBlocking {
        val store = SkinRepository(application, temp.newFolder())
        store.start(systemDark = false)
        val file = File(requireNotNull(System.getProperty("clickpilot.skin.fixtures")), "v1-complete-android.zip")
        val chosen = store.install(store.prepareImport(Uri.fromFile(file)))
        val start = System.nanoTime()
        store.select(chosen.id)
        val light = store.state.value.assets
        val lightReady = System.nanoTime()
        store.setThemeMode(SkinThemeMode.DARK)
        val dark = store.state.value.assets
        val darkReady = System.nanoTime()
        val lightBytes = light.images.values.sumOf { it.bitmap.allocationByteCount.toLong() }
        val darkBytes = dark.images.values.sumOf { it.bitmap.allocationByteCount.toLong() }
        assertTrue(lightBytes > 35L * 1024 * 1024 && darkBytes > 35L * 1024 * 1024)
        assertEquals(listOf(256, 208), light.images.getValue("controls/key-normal").slot.sourceSize)
        println("SDK 32 xxxhdpi decoded bytes light=$lightBytes dark=$darkBytes dual=${lightBytes + darkBytes} " +
            "lightMs=${(lightReady - start) / 1_000_000} darkMs=${(darkReady - lightReady) / 1_000_000}")
    }

    @Test fun transparentDirectionAndIconImagesExposeProgramFallback() = runBlocking {
        val store = SkinRepository(application, temp.newFolder())
        store.start(systemDark = false)
        val blank = rgbaPng(96, 96, 0)
        val file = writeSkin("Transparent.zip", arrowPath to blank, "android/light/icons/stop.png" to blank)
        val selected = store.install(store.prepareImport(file))
        store.select(selected.id)
        assertFalse("direction/arrow-up" in store.state.value.assets.images)
        assertFalse("icons/stop" in store.state.value.assets.images)
    }

    @Test fun aSecondInputDefersTheDurableSelectionAndCancellationRemovesTheDraft() = runBlocking {
        val root = temp.newFolder()
        val store = SkinRepository(application, root)
        store.start(systemDark = false)
        val file = writeSkin("Commit barrier.zip", arrowPath to rgbaPng(96, 96, 0xff771100.toInt()))
        val installed = store.install(store.prepareImport(file))
        val durable = File(root, "catalog-v1.json")
        val before = durable.readText()
        val gateReached = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val job = launch {
            withContext(SkinCommitGate {
                gateReached.complete(Unit)
                release.await()
            }) { store.select(installed.id) }
        }
        withTimeout(5_000) { gateReached.await() }
        assertNull(store.state.value.activeId)
        assertEquals(before, durable.readText())
        job.cancelAndJoin()
        assertFalse(File(root, "catalog-v1.json.new").exists())
        assertEquals(before, durable.readText())
        assertNull(store.state.value.activeId)

        val ready = CompletableDeferred<Unit>()
        val resumed = launch {
            withContext(SkinCommitGate {
                ready.complete(Unit)
                release.await()
            }) { store.select(installed.id) }
        }
        withTimeout(5_000) { ready.await() }
        assertNull(store.state.value.activeId)
        release.complete(Unit)
        resumed.join()
        assertEquals(installed.id, store.state.value.activeId)
        val restarted = SkinRepository(application, root)
        restarted.start(systemDark = false)
        assertEquals(installed.id, restarted.state.value.activeId)
    }

    @Test fun builtInEva08PersistsWithoutConsumingOrMutatingAnImportedEntry() = runBlocking {
        assumeTrue("private sample artwork", BuildConfig.PRIVATE_BUILTIN_SKINS)
        val directory = temp.newFolder()
        val repository = SkinRepository(application, directory)
        val fixtures = File(requireNotNull(System.getProperty("clickpilot.skin.fixtures")))
        repository.start(false)
        val imported = repository.install(repository.prepareImport(Uri.fromFile(File(fixtures, "v1-minimal.clickpilotskin"))))
        repository.select(imported.id)
        repository.select(EVA08_ID)

        val light = repository.state.value
        assertEquals(EVA08_ID, light.activeId)
        assertEquals(listOf(imported.id), light.installed.map { it.id })
        for (slot in listOf("surfaces/header", "direction/ring-normal", "direction/ring-pressed",
                            "touchpad/surface", "dock/background", "dock/tab-selected")) {
            assertNotNull(slot, light.assets.images[slot])
        }
        assertTrue(light.assets.palette.orEmpty().isNotEmpty())
        assertTrue(File(directory, "staging").listFiles().orEmpty().isEmpty())
        suspend fun assertProtected(action: suspend () -> Unit) {
            try {
                action()
                fail("Built-in EVA 08 was modified")
            } catch (error: SkinError) {
                assertEquals("stale_target", error.code)
            }
        }
        assertProtected { repository.remove(EVA08_ID) }
        assertProtected { repository.rename(EVA08_ID, "Replacement") }
        assertProtected { repository.rollback(EVA08_ID) }
        val pending = repository.prepareImport(Uri.fromFile(File(fixtures, "v1-minimal.clickpilotskin")))
        assertProtected { repository.install(pending, EVA08_ID) }
        repository.discard(pending)

        repository.setThemeMode(SkinThemeMode.DARK)
        val reopened = SkinRepository(application, directory)
        reopened.start(false)
        val restored = reopened.state.value
        assertEquals(EVA08_ID, restored.activeId)
        assertTrue(restored.assets.dark)
        assertNotEquals(light.assets.palette, restored.assets.palette)
        reopened.select(null)
        assertTrue(reopened.state.value.assets.images.isEmpty())
        reopened.select(imported.id)
        assertEquals(imported.id, reopened.state.value.activeId)
    }

    @Test fun repositoryPreservesRevisionAndThemeAcrossUpdateFailuresAndRestart() = runBlocking {
        val root = temp.newFolder()
        val store = SkinRepository(application, root)
        store.start(systemDark = false)
        val first = rgbaPng(96, 96, 0xffff0000.toInt())
        val second = rgbaPng(96, 96, 0xff0000ff.toInt())
        val firstUri = writeSkin("Sample.zip", arrowPath to first)
        val imported = store.prepareImport(firstUri)
        assertTrue(imported.sameNames.isEmpty())
        val entry = store.install(imported)
        assertNull(store.state.value.activeId)
        store.select(entry.id)
        val before = store.state.value.assets
        assertEquals(0xffff0000.toInt(), before.images.getValue("direction/arrow-up").bitmap.getPixel(0, 0))
        val same = store.prepareImport(writeSkin("Copy.clickpilotskin", arrowPath to first))
        assertEquals(listOf(entry), same.duplicates)
        assertEquals(entry, store.install(same))
        val damagedUri = writeSkin("Sample.zip", arrowPath to rgbaPng(97, 96))
        assertSuspendRejected("dimensions") { store.prepareImport(damagedUri) }
        assertEquals(before.generation, store.state.value.assets.generation)
        val pending = store.prepareImport(writeSkin("Sample.zip", arrowPath to second))
        assertEquals(listOf(entry), pending.sameNames)
        val updated = store.install(pending, entry.id)
        assertNotEquals(entry.revision, updated.revision)
        assertTrue(updated.canRollback)
        assertEquals(entry.id, store.state.value.activeId)
        assertEquals(0xff0000ff.toInt(), store.state.value.assets.images.getValue("direction/arrow-up").bitmap.getPixel(0, 0))
        // Readers holding the previous generation still have its immutable decoded pixels.
        assertEquals(0xffff0000.toInt(), before.images.getValue("direction/arrow-up").bitmap.getPixel(0, 0))
        store.setThemeMode(SkinThemeMode.DARK)
        assertTrue(store.state.value.assets.dark)
        assertTrue(store.state.value.assets.images.isEmpty())

        val restarted = SkinRepository(application, root)
        restarted.start(systemDark = false)
        assertEquals(SkinThemeMode.DARK, restarted.state.value.themeMode)
        assertEquals(entry.id, restarted.state.value.activeId)
        restarted.setThemeMode(SkinThemeMode.SYSTEM)
        assertFalse(restarted.state.value.assets.dark)
        restarted.rollback(entry.id)
        assertEquals(entry.revision, restarted.state.value.installed.single().revision)
        assertSuspendRejected("active_delete") { restarted.remove(entry.id) }
        restarted.rename(entry.id, "Custom")
        assertEquals("Custom", restarted.state.value.installed.single().name)
        restarted.select(null)
        assertNull(restarted.state.value.activeId)
        restarted.remove(entry.id)
        assertTrue(restarted.state.value.installed.isEmpty())
    }

    @Test fun providerReadFailuresLeaveTheActiveSkinAndPermitARetry() = runBlocking {
        val root = temp.newFolder()
        val store = SkinRepository(application, root)
        val original = writeSkin("Provider.zip", arrowPath to rgbaPng(96, 96, 0xffff0000.toInt()))
        val changed = writeSkin("Provider.zip", arrowPath to rgbaPng(96, 96, 0xff0000ff.toInt()))
        store.start(systemDark = false)
        val installed = store.install(store.prepareImport(original))
        store.select(installed.id)
        val before = store.state.value
        val provider = TestSkinDocuments(File(requireNotNull(changed.path)))
        val authority = "com.clickpilot.mobile.skin.test.documents"
        provider.attachInfo(application, ProviderInfo().apply { this.authority = authority })
        ShadowContentResolver.registerProviderInternal(authority, provider)
        val uri = Uri.parse("content://$authority/Provider.zip")

        for (failure in listOf("query", "permission", "unavailable")) {
            provider.failure = failure
            assertSuspendRejected("read") { store.prepareImport(uri) }
            assertEquals(before, store.state.value)
            assertTrue(File(root, "staging").list().isNullOrEmpty())
        }

        provider.failure = null
        val first = store.prepareImport(uri)
        val latest = store.prepareImport(uri)
        assertSuspendRejected("pending_expired") { store.install(first, installed.id) }
        assertEquals(before, store.state.value)
        val updated = store.install(latest, installed.id)
        assertNotEquals(installed.revision, updated.revision)
        assertTrue(updated.canRollback)
        assertEquals(installed.id, store.state.value.activeId)
    }

    private class TestSkinDocuments(private val archive: File) : ContentProvider() {
        var failure: String? = null

        override fun onCreate() = true
        override fun getType(uri: Uri) = "application/zip"
        override fun query(
            uri: Uri, projection: Array<out String>?, selection: String?,
            selectionArgs: Array<out String>?, sortOrder: String?,
        ): Cursor {
            if (failure == "query") throw SecurityException("Metadata access revoked")
            return MatrixCursor(arrayOf(OpenableColumns.DISPLAY_NAME)).apply { addRow(arrayOf(archive.name)) }
        }

        override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor = when (failure) {
            "permission" -> throw SecurityException("Document access revoked")
            "unavailable" -> throw java.io.FileNotFoundException("Provider lost the document")
            else -> ParcelFileDescriptor.open(archive, ParcelFileDescriptor.MODE_READ_ONLY)
        }

        override fun insert(uri: Uri, values: ContentValues?): Uri? = error("Read-only test provider")
        override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int =
            error("Read-only test provider")
        override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int =
            error("Read-only test provider")
    }

    @Test fun missingActiveAssetRecoversDefaultAndRetainsPriorVersion() = runBlocking {
        val root = temp.newFolder()
        val store = SkinRepository(application, root)
        store.start(systemDark = false)
        val original = store.install(store.prepareImport(writeSkin("Active.zip", arrowPath to rgbaPng(96, 96))))
        val different = writeSkin("Active.zip", arrowPath to rgbaPng(96, 96, 0xffaaaaaa.toInt()))
        val changed = store.install(store.prepareImport(different), original.id)
        store.select(original.id)
        val asset = File(root, "${changed.id}/${changed.revision}/light/direction/arrow-up.png")
        val expectedBytes = asset.readBytes()
        asset.writeBytes(byteArrayOf(1, 2, 3))
        val restarted = SkinRepository(application, root)
        restarted.start(systemDark = false)
        assertNull(restarted.state.value.activeId)
        assertNotNull(restarted.state.value.recoveryError)
        assertEquals("png", restarted.state.value.recoveryError?.code)
        assertEquals(listOf(changed), restarted.state.value.installed)
        restarted.rollback(changed.id)
        restarted.select(changed.id)
        assertEquals(original.revision, restarted.state.value.installed.single().revision)
        assertTrue(restarted.state.value.assets.images.isNotEmpty())
        val afterRecovery = SkinRepository(application, root)
        afterRecovery.start(systemDark = false)
        assertEquals(changed.id, afterRecovery.state.value.activeId)
        assertFalse(expectedBytes.contentEquals(asset.readBytes()))
    }

    @Test fun originalArchiveRepairsDamagedSameFingerprintRevisionAtChosenIdentity() = runBlocking {
        val root = temp.newFolder()
        val archive = writeSkin("Repair.zip", arrowPath to rgbaPng(96, 96))
        val initial = SkinRepository(application, root)
        initial.start(systemDark = false)
        val installed = initial.install(initial.prepareImport(archive))
        initial.select(installed.id)
        val file = File(root, "${installed.id}/${installed.revision}/light/direction/arrow-up.png")
        val original = file.readBytes()
        file.writeBytes(byteArrayOf(1, 2, 3))

        val restarted = SkinRepository(application, root)
        restarted.start(systemDark = false)
        assertNull(restarted.state.value.activeId)
        val replacement = restarted.prepareImport(archive)
        assertTrue(replacement.duplicates.isEmpty())
        assertEquals(listOf(installed), replacement.sameNames)
        assertEquals(installed, restarted.install(replacement, updateId = installed.id))
        assertTrue(original.contentEquals(file.readBytes()))
        restarted.select(installed.id)
        val duplicated = restarted.prepareImport(archive)
        assertEquals(listOf(installed), duplicated.duplicates)
        assertEquals(installed, restarted.install(duplicated))
        assertEquals(listOf(installed), restarted.state.value.installed)
        assertNotNull(restarted.state.value.assets.images["direction/arrow-up"])
    }

    @Test fun failedIndexCommitDoesNotPublishOrReplaceActiveSnapshot() = runBlocking {
        val root = temp.newFolder()
        val store = SkinRepository(application, root)
        store.start(systemDark = false)
        val initial = store.install(store.prepareImport(writeSkin("Keep.zip", arrowPath to rgbaPng(96, 96))))
        store.select(initial.id)
        val state = store.state.value
        val updated = store.prepareImport(writeSkin("Keep.zip", arrowPath to rgbaPng(96, 96, 0xffeeeeee.toInt())))
        val obstruction = File(root, "catalog-v1.json.new")
        assertTrue(obstruction.mkdir())
        assertSuspendRejected("storage") { store.install(updated, initial.id) }
        assertEquals(state, store.state.value)
        assertTrue(obstruction.delete())
        val restarted = SkinRepository(application, root)
        restarted.start(systemDark = false)
        assertEquals(initial, restarted.state.value.installed.single())
        assertFalse(File(root, "${initial.id}/${updated.revision}").exists())
        assertEquals(initial.id, restarted.state.value.activeId)
    }

    @Test fun backsOutInterruptedImportAndExpiresCanceledTicket() = runBlocking {
        val root = temp.newFolder()
        val store = SkinRepository(application, root)
        store.start(systemDark = true)
        val source = writeSkin("Cancel.zip", arrowPath to rgbaPng(96, 96))
        val pending = store.prepareImport(source)
        store.discard(pending)
        assertSuspendRejected("pending_expired") { store.install(pending) }
        val interrupted = store.prepareImport(source)
        assertTrue(File(root, "staging/${interrupted.token}").exists())
        val restarted = SkinRepository(application, root)
        restarted.start(systemDark = true)
        assertFalse(File(root, "staging/${interrupted.token}").exists())
        assertTrue(restarted.state.value.assets.dark)
        assertTrue(restarted.state.value.installed.isEmpty())
    }

    @Test fun thirtyRepositoryCyclesKeepOnePreviousRevisionAndStableDefault() = runBlocking {
        val root = temp.newFolder()
        val store = SkinRepository(application, root)
        store.start(systemDark = false)
        val initial = store.install(store.prepareImport(writeSkin("Loop.zip", arrowPath to rgbaPng(96, 96))))
        repeat(30) { index ->
            store.select(initial.id)
            val revision = rgbaPng(96, 96, 0xff000000.toInt() or (index + 1))
            val candidate = store.prepareImport(writeSkin("Loop.zip", arrowPath to revision))
            store.install(candidate, initial.id)
            store.rollback(initial.id)
            assertEquals(initial.revision, store.state.value.installed.single().revision)
            store.select(null)
            assertTrue(store.state.value.assets.images.isEmpty())
            assertEquals(2, File(root, initial.id).listFiles()?.size)
        }
    }

    private fun prepare(bytes: ByteArray) = importer.prepare(bytes.inputStream(), temp.newFolder())

    private fun assertRejected(code: String, bytes: ByteArray) {
        try {
            prepare(bytes)
            fail("Expected $code")
        } catch (error: SkinError) {
            assertEquals(code, error.code)
        }
    }

    private suspend fun assertSuspendRejected(code: String, block: suspend () -> Unit) {
        try {
            block()
            fail("Expected $code")
        } catch (error: SkinError) {
            assertEquals(code, error.code)
        }
    }

    private fun writeSkin(name: String, vararg entries: Pair<String, ByteArray>): Uri {
        val file = File(temp.newFolder(), name)
        file.writeBytes(zip("skin.json" to manifest, *entries))
        return Uri.fromFile(file)
    }

    private fun zip(vararg entries: Pair<String, ByteArray>): ByteArray {
        val bytes = ByteArrayOutputStream()
        ZipOutputStream(bytes).use { zip ->
            for ((name, content) in entries) {
                zip.putNextEntry(ZipEntry(name))
                zip.write(content)
                zip.closeEntry()
            }
        }
        return bytes.toByteArray()
    }

    private fun rgbaPng(width: Int, height: Int, color: Int = 0xff222222.toInt()): ByteArray {
        val pixel = rgba(color)
        val row = ByteArray(width * 4) { pixel[it % 4] }
        return png(width, height, 8, 6, row.size, row)
    }

    private fun palettePng(colors: List<Int>): ByteArray {
        val row = ByteArray(512 * 4)
        for ((index, color) in colors.withIndex()) {
            for (x in 0 until 32) rgba(color).copyInto(row, (index * 32 + x) * 4)
        }
        return png(512, 32, 8, 6, row.size, row)
    }

    private fun rgba(color: Int) = byteArrayOf(
        (color ushr 16).toByte(), (color ushr 8).toByte(), color.toByte(), (color ushr 24).toByte(),
    )

    private fun png(
        width: Int, height: Int, depth: Int, color: Int, rowSize: Int, row: ByteArray,
        extra: List<Pair<String, ByteArray>> = emptyList(),
    ): ByteArray {
        val header = ByteArrayOutputStream()
        DataOutputStream(header).use {
            it.writeInt(width)
            it.writeInt(height)
            it.write(byteArrayOf(depth.toByte(), color.toByte(), 0, 0, 0))
        }
        val pixels = ByteArrayOutputStream()
        DeflaterOutputStream(pixels).use { stream ->
            repeat(height) {
                stream.write(0)
                stream.write(row, 0, rowSize)
            }
        }
        val out = ByteArrayOutputStream()
        DataOutputStream(out).use {
            it.write(byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10))
            it.chunk("IHDR", header.toByteArray())
            for ((type, bytes) in extra) it.chunk(type, bytes)
            it.chunk("IDAT", pixels.toByteArray())
            it.chunk("IEND", byteArrayOf())
        }
        return out.toByteArray()
    }

    private fun DataOutputStream.chunk(type: String, payload: ByteArray) {
        val name = type.toByteArray(Charsets.US_ASCII)
        val crc = CRC32().apply { update(name); update(payload) }
        writeInt(payload.size)
        write(name)
        write(payload)
        writeInt(crc.value.toInt())
    }

    private fun commonCode(code: String) = when (code) {
        "compression", "archive", "root" -> "structure"
        "entry_type", "duplicate", "path_conflict" -> "path"
        "archive_limit", "manifest_limit", "png_limit", "image_budget", "entry_limit",
        "ratio", "total_limit" -> "budget"
        "nested_archive" -> "nested"
        "manifest_missing" -> "manifest"
        "format_version", "contract_version" -> "version"
        "no_assets" -> "no-assets"
        "animated_png" -> "png"
        "palette_solid", "palette_contrast" -> "palette"
        else -> code
    }
}
