package com.clickpilot.mobile.skin

import android.content.res.AssetManager
import android.graphics.Bitmap
import android.util.JsonReader
import android.util.JsonToken
import org.json.JSONArray
import org.json.JSONObject
import java.io.StringReader
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.text.Normalizer
import java.util.Locale
import kotlin.math.pow

internal class SkinError(
    val code: String,
    val path: String? = null,
    val actual: String? = null,
    val expected: String? = null,
    cause: Throwable? = null,
) : Exception(listOfNotNull(code, path, actual, expected).joinToString(" | "), cause)

internal data class SkinWarning(val code: String, val path: String)

internal enum class SkinThemeMode { SYSTEM, LIGHT, DARK }

internal data class SkinSlot(
    val id: String,
    val path: String,
    val scaleMode: String,
    val sourceSize: List<Int>,
    val sourceSlice: List<Int>,
    val capInsets: List<Int>,
    val minimumSize: List<Int>,
    val fallback: String?,
)

internal data class SkinBitmap(
    val bitmap: Bitmap,
    val slot: SkinSlot,
    val hasVisiblePixels: Boolean = true,
)

internal data class SkinAssets(
    val generation: Long = 0,
    val dark: Boolean = false,
    val images: Map<String, SkinBitmap> = emptyMap(),
    val palette: List<Int>? = null,
    val missing: List<String> = emptyList(),
    val transparent: Int = 0,
)

internal data class SkinBudgets(
    val archiveBytes: Long,
    val totalBytes: Long,
    val entries: Int,
    val pngEdge: Int,
    val pngPixels: Long,
    val pngBytes: Int,
    val jsonBytes: Int,
    val ratio: Long,
    val decodedBytes: Long,
)

internal class SkinContract private constructor(
    private val format: String,
    val formatVersion: Int,
    val contractVersion: Int,
    val slots: Map<String, SkinSlot>,
    val budgets: SkinBudgets,
    private val paletteSize: List<Int>,
    private val paletteRoles: List<String>,
    private val textPairs: List<List<Int>>,
    private val boundaryPairs: List<List<Int>>,
) {
    fun validateManifest(bytes: ByteArray): Map<String, String> {
        val manifest = try {
            val source = decodeUtf8(bytes)
            if (source.startsWith('\uFEFF')) throw SkinError("manifest", "skin.json")
            JsonReader(StringReader(source)).use { reader ->
                val result = readJson(reader, 0) as? Map<*, *> ?: throw SkinError("manifest", "skin.json")
                if (reader.peek() != JsonToken.END_DOCUMENT) throw SkinError("manifest", "skin.json")
                result
            }
        } catch (error: SkinError) {
            throw error
        } catch (error: Exception) {
            throw SkinError("manifest", "skin.json", cause = error)
        }
        if (manifest["format"] != format) throw SkinError("manifest", "skin.json")
        val version = strictInteger(manifest["formatVersion"])
        strictInteger(manifest["templateRevision"], positive = true)
        val versions = manifest["assetContract"] as? Map<*, *> ?: throw SkinError("manifest", "skin.json")
        val platformVersions = versions.mapValues { (_, raw) -> strictInteger(raw, positive = true) }
        if (version != formatVersion.toString()) {
            throw SkinError("format_version", "skin.json", version, formatVersion.toString())
        }
        val localVersion = platformVersions["android"]
        if (localVersion != contractVersion.toString()) {
            throw SkinError("contract_version", "skin.json", localVersion, contractVersion.toString())
        }
        return if ("metadata" in manifest) checkedSkinMetadata(manifest["metadata"]) else emptyMap()
    }

    fun validatePalette(bitmap: Bitmap, path: String): List<Int> {
        val width = paletteSize[0]
        val height = paletteSize[1]
        val pixels = IntArray(width * height)
        bitmap.getPixels(pixels, 0, width, 0, 0, width, height)
        val block = width / paletteRoles.size
        val colors = paletteRoles.indices.map { index ->
            val first = pixels[index * block]
            for (y in 0 until height) {
                for (x in index * block until (index + 1) * block) {
                    if (first ushr 24 != 0xff || pixels[y * width + x] != first) {
                        throw SkinError("palette_solid", path, describeRole(index))
                    }
                }
            }
            first
        }
        for ((pairs, minimum) in listOf(textPairs to 4.5, boundaryPairs to 3.0)) {
            for ((foreground, background) in pairs) {
                val a = luminance(colors[foreground])
                val b = luminance(colors[background])
                val contrast = (maxOf(a, b) + 0.05) / (minOf(a, b) + 0.05)
                if (contrast < minimum) {
                    val detail = "%s / %s (%.2f:1)".format(
                        Locale.ROOT, describeRole(foreground), describeRole(background), contrast,
                    )
                    throw SkinError("palette_contrast", path, detail, "$minimum:1")
                }
            }
        }
        return colors
    }

    private fun describeRole(index: Int) = "#${index + 1} (${paletteRoles[index]})"

    private fun luminance(color: Int): Double {
        fun channel(shift: Int): Double {
            val value = ((color ushr shift) and 0xff) / 255.0
            return if (value <= 0.04045) value / 12.92 else ((value + 0.055) / 1.055).pow(2.4)
        }
        return 0.2126 * channel(16) + 0.7152 * channel(8) + 0.0722 * channel(0)
    }

    companion object {
        fun load(assets: AssetManager): SkinContract {
            val json = assets.open("skin-spec/registry-v1.json").bufferedReader(Charsets.UTF_8)
                .use { JSONObject(it.readText()) }
            val version = json.getJSONObject("assetContract").getInt("android")
            val definitions = json.getJSONArray("slots").objects()
                .filter { it.getString("platform") == "android" && it.getInt("contractVersion") == version }
            val slots = definitions.associate {
                val path = it.getString("relativePath")
                val rawFallback = it.optString("stateFallback", "")
                val fallback = rawFallback.takeIf { base -> base.isNotEmpty() && base != "null" }
                path to SkinSlot(
                    it.getString("slotId"),
                    path,
                    it.getString("scaleMode"),
                    it.getJSONArray("sourceSizePx").ints(),
                    it.getJSONArray("sourceSlicePx").ints(),
                    it.getJSONArray("capInsetsLogical").ints(),
                    it.getJSONArray("minimumDisplaySize").ints(),
                    fallback,
                )
            }
            val budgets = json.getJSONObject("budgets")
            val palette = json.getJSONObject("palette")
            fun pairs(name: String): List<List<Int>> {
                val array = palette.getJSONArray(name)
                return (0 until array.length()).map { array.getJSONArray(it).ints() }
            }
            check(slots.size == definitions.size && "palette.png" in slots)
            check(slots.values.all { slot -> slot.fallback == null || (slot.fallback in slots && slots.getValue(slot.fallback).fallback == null) })
            return SkinContract(
                json.getString("format"),
                json.getInt("formatVersion"),
                version,
                slots.toMap(),
                SkinBudgets(
                    budgets.getLong("archiveBytes"), budgets.getLong("totalBytes"), budgets.getInt("entries"),
                    budgets.getInt("pngEdge"), budgets.getLong("pngPixels"), budgets.getInt("pngBytes"),
                    budgets.getInt("jsonBytes"), budgets.getLong("ratio"), budgets.getLong("decodedBytes"),
                ),
                palette.getJSONArray("size").ints(),
                palette.getJSONArray("roles").strings(),
                pairs("textPairs"),
                pairs("boundaryPairs"),
            )
        }
    }
}

private val skinMetadataLimits = mapOf("name" to 80, "author" to 80, "version" to 32,
    "description" to 280, "source" to 160)

internal fun checkedSkinMetadata(value: Any?, error: String = "manifest"): Map<String, String> {
    val fields = value as? Map<*, *> ?: throw SkinError(error, "skin.json", "metadata")
    return fields.entries.associate { (key, field) ->
        val name = key as? String ?: throw SkinError(error, "skin.json", "metadata")
        val limit = skinMetadataLimits[name] ?: throw SkinError(error, "skin.json", "metadata.$name")
        val text = field as? String ?: throw SkinError(error, "skin.json", "metadata.$name")
        val normalized = Normalizer.normalize(text, Normalizer.Form.NFC)
        val hasControls = text.codePoints().anyMatch { point ->
            when (Character.getType(point)) {
                Character.CONTROL.toInt(), Character.FORMAT.toInt(), Character.SURROGATE.toInt(),
                Character.LINE_SEPARATOR.toInt(), Character.PARAGRAPH_SEPARATOR.toInt() -> true
                else -> false
            }
        }
        if (text.isEmpty() || text != text.trim() || normalized.codePointCount(0, normalized.length) > limit ||
            '<' in text || '>' in text || hasControls
        ) throw SkinError(error, "skin.json", "metadata.$name")
        name to normalized
    }
}

private data class JsonNumber(val source: String)

private val integerPattern = Regex("-?(0|[1-9][0-9]*)")

private fun strictInteger(value: Any?, positive: Boolean = false): String {
    val number = (value as? JsonNumber)?.source
    if (number == null || number.removePrefix("-").length > 4300 || !integerPattern.matches(number) ||
        (positive && number.first() !in '1'..'9')
    ) throw SkinError("manifest", "skin.json")
    return number
}

private fun readJson(reader: JsonReader, depth: Int): Any? {
    if (depth > 16) throw SkinError("manifest", "skin.json")
    return when (reader.peek()) {
        JsonToken.BEGIN_OBJECT -> {
            reader.beginObject()
            val values = mutableMapOf<String, Any?>()
            while (reader.hasNext()) {
                val name = reader.nextName()
                if (values.containsKey(name)) throw SkinError("manifest", "skin.json")
                values[name] = readJson(reader, depth + 1)
            }
            reader.endObject()
            values
        }
        JsonToken.BEGIN_ARRAY -> {
            reader.beginArray()
            while (reader.hasNext()) readJson(reader, depth + 1)
            reader.endArray()
            Unit
        }
        JsonToken.STRING -> reader.nextString()
        JsonToken.NUMBER -> JsonNumber(reader.nextString())
        JsonToken.BOOLEAN -> reader.nextBoolean()
        JsonToken.NULL -> { reader.nextNull(); null }
        else -> throw SkinError("manifest", "skin.json")
    }
}

internal fun decodeUtf8(bytes: ByteArray): String {
    return Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
}

internal fun prohibitedCharacter(codePoint: Int) = when (Character.getType(codePoint)) {
    Character.CONTROL.toInt(), Character.FORMAT.toInt(), Character.SURROGATE.toInt() -> true
    else -> false
}

internal fun canonicalSkinName(value: String): String {
    val normalized = Normalizer.normalize(value, Normalizer.Form.NFC)
    return Normalizer.normalize(normalized.uppercase(Locale.ROOT).lowercase(Locale.ROOT), Normalizer.Form.NFC)
}

internal fun digestHex(bytes: ByteArray): String {
    val digits = "0123456789abcdef"
    return buildString(bytes.size * 2) {
        for (byte in bytes) {
            val value = byte.toInt() and 0xff
            append(digits[value ushr 4])
            append(digits[value and 15])
        }
    }
}

internal fun sha256(bytes: ByteArray): String =
    digestHex(MessageDigest.getInstance("SHA-256").digest(bytes))

private fun JSONArray.objects(): List<JSONObject> = (0 until length()).map(::getJSONObject)
private fun JSONArray.ints(): List<Int> = (0 until length()).map(::getInt)
private fun JSONArray.strings(): List<String> = (0 until length()).map(::getString)
