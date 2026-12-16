package com.clickpilot.mobile.skin

import android.content.res.AssetManager
import org.json.JSONObject
import java.io.OutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

internal const val ANDROID_SKIN_TEMPLATE = "ButtonPoint-Skin-Template-Android.zip"
private const val WINDOWS_SKIN_TEMPLATE = "ButtonPoint-Skin-Template-Windows.zip"
private const val SHARING_SAMPLE = "ButtonPoint-Skin-EVA-08-Dual.clickpilotskin"
private val basicTemplate = mapOf(
    "windows" to setOf("surfaces/titlebar.png", "surfaces/sidebar.png", "app/title.png", "controls/button-normal.png"),
    "android" to setOf("surfaces/header.png", "surfaces/device-card-normal.png", "touchpad/surface.png", "dock/background.png"),
)

internal data class SkinTemplateOptions(
    val platform: String,
    val theme: String,
    val complete: Boolean,
    val example: Boolean,
    val metadata: Map<String, String>,
) {
    fun encode(): String = JSONObject().apply {
        put("platform", platform)
        put("theme", theme)
        put("complete", complete)
        put("example", example)
        put("metadata", JSONObject(checkedSkinMetadata(metadata)))
    }.toString()

    companion object {
        fun decode(value: String): SkinTemplateOptions {
            val options = JSONObject(value)
            val metadata = options.getJSONObject("metadata")
            return SkinTemplateOptions(
                options.getString("platform"), options.getString("theme"), options.getBoolean("complete"),
                options.getBoolean("example"),
                checkedSkinMetadata(metadata.keys().asSequence().associateWith(metadata::get)),
            )
        }
    }
}

internal fun writeSkinTemplate(assets: AssetManager, output: OutputStream, options: SkinTemplateOptions) {
    val platforms = when (options.platform) {
        "dual" -> listOf("windows", "android")
        "android", "windows" -> listOf(options.platform)
        else -> throw SkinError("manifest")
    }
    val themes = when (options.theme) {
        "both" -> setOf("light", "dark")
        "light", "dark" -> setOf(options.theme)
        else -> throw SkinError("manifest")
    }
    val sources = if (options.example) listOf(SHARING_SAMPLE) else platforms.map {
        if (it == "windows") WINDOWS_SKIN_TEMPLATE else ANDROID_SKIN_TEMPLATE
    }
    val entries = linkedMapOf<String, ByteArray>()
    val atlas = mutableListOf<String>()
    for (source in sources) {
        ZipInputStream(assets.open("skin-spec/$source")).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                if (entry.isDirectory || entry.name in entries) continue
                val parts = entry.name.split('/', limit = 3)
                if (entry.name == "guides/slots.tsv") {
                    val lines = zip.readBytes().toString(Charsets.UTF_8).removePrefix("\uFEFF").trimEnd().lines()
                    atlas += if (atlas.isEmpty()) lines else lines.drop(1)
                } else if (entry.name in setOf("skin.json", "README.txt", "LICENSE.txt", "ARTWORK-NOTES.txt") ||
                    entry.name.startsWith("guides/") || (parts.size == 3 && parts[0] in platforms && parts[1] in themes &&
                        (options.complete || options.example || parts[2] in basicTemplate.getValue(parts[0])))
                ) {
                    entries[entry.name] = zip.readBytes()
                }
            }
        }
    }
    if (atlas.isNotEmpty()) entries["guides/slots.tsv"] = ("\uFEFF" + atlas.joinToString("\n") + "\n").toByteArray()
    val manifest = JSONObject(entries.getValue("skin.json").toString(Charsets.UTF_8))
    manifest.put("metadata", JSONObject(checkedSkinMetadata(options.metadata)))
    if ("windows" !in platforms) manifest.remove("appearance")
    entries["skin.json"] = manifest.toString().toByteArray()
    ZipOutputStream(output).use { zip ->
        for ((name, bytes) in entries.toSortedMap()) {
            zip.putNextEntry(ZipEntry(name).apply { time = 1767225600000L })
            zip.write(bytes)
            zip.closeEntry()
        }
    }
}
