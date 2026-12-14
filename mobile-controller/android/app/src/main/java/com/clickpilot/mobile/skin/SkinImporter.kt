package com.clickpilot.mobile.skin

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ColorSpace
import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.RandomAccessFile
import java.security.MessageDigest
import java.util.zip.CRC32
import java.util.zip.DataFormatException
import java.util.zip.Inflater

private const val BUFFER_SIZE = 32 * 1024

internal data class ValidatedSkin(
    val fingerprint: String,
    val resources: Map<String, String>,
    val warnings: List<SkinWarning>,
    val metadata: Map<String, String> = emptyMap(),
)

internal class SkinImporter(private val contract: SkinContract) {
    private val limits = contract.budgets

    /**
     * Copies the provider stream before using ZIP offsets. Only registry entries ever become files.
     * Caller owns the fresh private staging directory and its cleanup on failure or cancellation.
     */
    fun prepare(source: InputStream, staging: File, checkActive: () -> Unit = {}): ValidatedSkin {
        val archive = File(staging, "package.tmp")
        try {
            archive.outputStream().use { output ->
                val buffer = ByteArray(BUFFER_SIZE)
                var copied = 0L
                while (true) {
                    checkActive()
                    val count = source.read(buffer)
                    if (count < 0) break
                    if (count == 0) throw SkinError("read")
                    copied += count
                    if (copied > limits.archiveBytes) throw SkinError("archive_limit")
                    output.write(buffer, 0, count)
                }
            }
            return RandomAccessFile(archive, "r").use { file ->
                val members = readDirectory(file, limits)
                validateResources(file, members, staging, checkActive)
            }
        } catch (error: IOException) {
            throw SkinError("storage", cause = error)
        } finally {
            archive.delete()
        }
    }

    private fun validateResources(
        file: RandomAccessFile,
        members: List<ZipMember>,
        staging: File,
        checkActive: () -> Unit,
    ): ValidatedSkin {
        val manifest = members.singleOrNull {
            !isJunk(it.key) && it.key.substringAfterLast('/') == "skin.json"
        } ?: throw SkinError("manifest_missing", "skin.json")
        val manifestComponents = manifest.key.split('/')
        if (manifest.directory || manifestComponents.size > 2) throw SkinError("manifest", manifest.name)
        val root = if (manifestComponents.size == 2) manifestComponents.first() + "/" else ""
        for (member in members) {
            if (root.isNotEmpty() && member.key != root.dropLast(1) && !member.key.startsWith(root) && !isJunk(member.key)) {
                throw SkinError("root", member.name)
            }
        }
        if (manifest.size > limits.jsonBytes) throw SkinError("manifest_limit", manifest.name)
        val metadata = contract.validateManifest(stream(file, manifest, true, checkActive))

        val images = linkedMapOf<String, ImportedPng>()
        var decoded = 0L
        val warnings = mutableListOf<SkinWarning>()
        for (member in members) {
            checkActive()
            if (member === manifest) continue
            val path = member.key.removePrefix(root)
            if (!member.directory && isNestedArchiveName(path)) throw SkinError("nested_archive", member.name)
            val platformPrefix = path.startsWith("android/light/") || path.startsWith("android/dark/")
            val themedPath = path.removePrefix("android/")
            val slot = if (platformPrefix && !member.directory) contract.slots[themedPath.substringAfter('/')] else null
            if (slot != null) {
                if (member.size > limits.pngBytes) throw SkinError("png_limit", member.name)
                decoded += 4L * slot.sourceSize[0] * slot.sourceSize[1]
                if (decoded > limits.decodedBytes) throw SkinError("image_budget", member.name)
            }
            val raw = stream(file, member, slot != null, checkActive)
            if (looksNested(raw)) throw SkinError("nested_archive", member.name)
            if (slot == null) continue
            val sanitized = PngSanitizer(limits).validate(raw, member.name, slot, checkActive)
            val bitmap = decodeSkinBitmap(sanitized, slot, member.name)
            try {
                if (slot.scaleMode == "palette") contract.validatePalette(bitmap, member.name)
            } finally {
                bitmap.recycle()
            }
            val target = File(staging, themedPath)
            requireDirectory(target.parentFile!!)
            target.outputStream().use { output ->
                output.write(sanitized)
                output.fd.sync()
            }
            images[themedPath] = ImportedPng(slot, sha256(raw), sha256(sanitized))
        }

        // A state on its own cannot redefine which interaction states exist.
        val effective = images.filter { (path, image) ->
            val base = image.slot.fallback
            if (base == null || (path.substringBefore('/') + "/" + base) in images) {
                true
            } else {
                File(staging, path).delete()
                warnings += SkinWarning("orphan_state", path)
                false
            }
        }.toSortedMap()
        if (effective.isEmpty()) throw SkinError("no_assets")
        val digest = MessageDigest.getInstance("SHA-256")
        digest.update("clickpilot-skin-v1\nandroid\n${contract.contractVersion}\n".toByteArray(Charsets.US_ASCII))
        for ((name, image) in effective) {
            digest.update("$name\t${image.originalHash}\n".toByteArray(Charsets.US_ASCII))
        }
        return ValidatedSkin(digestHex(digest.digest()), effective.mapValues { it.value.storedHash }, warnings, metadata)
    }
}

private data class ImportedPng(val slot: SkinSlot, val originalHash: String, val storedHash: String)

internal fun requireDirectory(file: File) {
    if (!file.isDirectory && !file.mkdirs() && !file.isDirectory) throw SkinError("storage")
}

internal fun decodeSkinBitmap(bytes: ByteArray, slot: SkinSlot, path: String, sample: Int = 1): Bitmap {
    val preferred = BitmapFactory.Options().apply {
        inPreferredConfig = Bitmap.Config.ARGB_8888
        inPreferredColorSpace = ColorSpace.get(ColorSpace.Named.SRGB)
        inScaled = false
        inSampleSize = sample
    }
    val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, preferred)
        ?: throw SkinError("png", path)
    if (bitmap.width != slot.sourceSize[0] / sample || bitmap.height != slot.sourceSize[1] / sample ||
        bitmap.config != Bitmap.Config.ARGB_8888 || bitmap.colorSpace?.isSrgb != true
    ) {
        bitmap.recycle()
        throw SkinError("png", path)
    }
    return bitmap
}

private data class ZipMember(
    val name: String,
    val key: String,
    val nameBytes: ByteArray,
    val directory: Boolean,
    val method: Int,
    val flags: Int,
    val crc: Long,
    val compressed: Long,
    val size: Long,
    val headerOffset: Long,
    var dataOffset: Long = 0,
    var endOffset: Long = 0,
)

private fun readDirectory(file: RandomAccessFile, limits: SkinBudgets): List<ZipMember> {
    val length = file.length()
    if (length < 22) throw SkinError("archive")
    // EOCD and the largest permitted ZIP comment fit in a fixed 64 KiB read.
    val tailStart = maxOf(0, length - 22 - 65_535)
    val tail = file.bytesAt(tailStart, (length - tailStart).toInt())
    val ending = (tail.size - 22 downTo 0).firstOrNull {
        tail.u32le(it) == 0x06054b50L && it + 22 + tail.u16le(it + 20) == tail.size
    } ?: throw SkinError("archive")
    val count = tail.u16le(ending + 10)
    val centralSize = tail.u32le(ending + 12)
    val central = tail.u32le(ending + 16)
    if (tail.u16le(ending + 4) != 0 || tail.u16le(ending + 6) != 0 ||
        tail.u16le(ending + 8) != count || central + centralSize != tailStart + ending
    ) throw SkinError("archive")
    if (count > limits.entries) throw SkinError("entry_limit")

    var offset = central
    var total = 0L
    val members = mutableListOf<ZipMember>()
    val paths = HashMap<String, Boolean>()
    repeat(count) {
        if (offset + 46 > central + centralSize) throw SkinError("archive")
        val header = file.bytesAt(offset, 46)
        if (header.u32le(0) != 0x02014b50L || header.u16le(34) != 0) throw SkinError("archive")
        val flags = header.u16le(8)
        val method = header.u16le(10)
        val allowedFlags = 0x0808 or (if (method == 8) 0x0006 else 0)
        if (method !in listOf(0, 8) || (flags and allowedFlags.inv()) != 0) throw SkinError("compression")
        val nameLength = header.u16le(28)
        val next = offset + 46 + nameLength + header.u16le(30) + header.u16le(32)
        if (nameLength !in 1..2048) throw SkinError("path")
        if (next > central + centralSize) throw SkinError("archive")
        val rawName = file.bytesAt(offset + 46, nameLength)
        validateZipExtra(file.bytesAt(offset + 46 + nameLength, header.u16le(30)))
        val name = try {
            if (flags and 0x0800 != 0) decodeUtf8(rawName) else decodeCp437(rawName)
        } catch (error: Exception) {
            throw SkinError("path", cause = error)
        }
        val directory = name.endsWith('/')
        val path = checkedPath(name, directory)
        val attributes = header.u32le(38)
        val dosAttributes = attributes.toInt() and 0xffff
        val unixType = if (header.u16le(4) ushr 8 == 3) (attributes ushr 28).toInt() else 0
        if ((dosAttributes and 0x0400) != 0 ||
            ((dosAttributes and 0x0010) != 0 && !directory) ||
            (unixType != 0 && unixType != (if (directory) 4 else 8))
        ) throw SkinError("entry_type", name)
        if (paths.putIfAbsent(path, directory) != null) throw SkinError("duplicate", name)
        val compressed = header.u32le(20)
        val size = header.u32le(24)
        if (compressed >= 0xffffffffL || size >= 0xffffffffL || (directory && size != 0L) ||
            (method == 0 && compressed != size)
        ) throw SkinError("archive", name)
        if (size > maxOf(1L, compressed) * limits.ratio) throw SkinError("ratio", name)
        total += size
        if (total > limits.totalBytes) throw SkinError("total_limit", name)
        members += ZipMember(
            name, path, rawName, directory, method, flags, header.u32le(16), compressed, size, header.u32le(42),
        )
        offset = next
    }
    if (offset != central + centralSize) throw SkinError("archive")
    for (key in paths.keys) {
        var parent = key.substringBeforeLast('/', "")
        while (parent.isNotEmpty()) {
            if (paths[parent] == false) throw SkinError("path_conflict", key)
            parent = parent.substringBeforeLast('/', "")
        }
    }
    var nextOffset = 0L
    for (member in members.sortedBy { it.headerOffset }) {
        if (member.headerOffset != nextOffset) throw SkinError("archive", member.name)
        checkLocal(file, member, central)
        nextOffset = member.endOffset
    }
    if (nextOffset != central) throw SkinError("archive")
    return members
}

private val windowsSpecial = Regex("(?i)^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\\$|conout\\$)$")

private fun checkedPath(name: String, directory: Boolean): String {
    val path = if (directory) name.dropLast(1) else name
    val components = path.split('/')
    if (name.codePoints().anyMatch(::prohibitedCharacter)) throw SkinError("path")
    if (components.size > 32 || components.any { part ->
            part.isEmpty() || part == "." || part == ".." || part.startsWith(' ') || part.endsWith(' ') ||
                part.endsWith('.') || part.any { it in "\\<>:\"|?*" } ||
                windowsSpecial.matches(canonicalSkinName(part.substringBefore('.').trimEnd(' ')))
        }
    ) throw SkinError("path", name)
    return canonicalSkinName(path)
}

private fun checkLocal(file: RandomAccessFile, member: ZipMember, central: Long) {
    val offset = member.headerOffset
    if (offset + 30 > central) throw SkinError("archive", member.name)
    val header = file.bytesAt(offset, 30)
    val nameLength = header.u16le(26)
    val data = offset + 30 + nameLength + header.u16le(28)
    val dataEnd = data + member.compressed
    if (header.u32le(0) != 0x04034b50L || header.u16le(6) != member.flags ||
        header.u16le(8) != member.method || dataEnd > central ||
        nameLength != member.nameBytes.size ||
        !file.bytesAt(offset + 30, nameLength).contentEquals(member.nameBytes)
    ) throw SkinError("archive", member.name)
    validateZipExtra(file.bytesAt(offset + 30 + nameLength, header.u16le(28)))
    val descriptor = (member.flags and 0x0008) != 0
    val local = listOf(header.u32le(14), header.u32le(18), header.u32le(22))
    val expected = listOf(member.crc, member.compressed, member.size)
    if (local != expected && (!descriptor || local.any { it != 0L })) {
        throw SkinError("archive", member.name)
    }
    member.dataOffset = data
    member.endOffset = if (descriptor) {
        fun matches(pos: Long): Boolean {
            if (pos + 12 > central) return false
            val trailer = file.bytesAt(pos, 12)
            return trailer.u32le(0) == member.crc && trailer.u32le(4) == member.compressed &&
                trailer.u32le(8) == member.size
        }
        when {
            dataEnd + 16 <= central && file.bytesAt(dataEnd, 4).u32le(0) == 0x08074b50L &&
                matches(dataEnd + 4) -> dataEnd + 16
            matches(dataEnd) -> dataEnd + 12
            else -> throw SkinError("archive", member.name)
        }
    } else dataEnd
}

private fun validateZipExtra(bytes: ByteArray) {
    var offset = 0
    while (offset < bytes.size) {
        if (bytes.size - offset < 4) throw SkinError("archive")
        val id = bytes.u16le(offset)
        val length = bytes.u16le(offset + 2)
        if (id == 0x0001 || id == 0x756e || (id == 0x000d && length > 12)) throw SkinError("archive")
        offset += 4 + length
        if (offset > bytes.size) throw SkinError("archive")
    }
}

private fun stream(
    file: RandomAccessFile,
    member: ZipMember,
    collect: Boolean,
    checkActive: () -> Unit,
): ByteArray {
    val output = if (collect) ByteArrayOutputStream(minOf(member.size.toInt(), BUFFER_SIZE)) else null
    val crc = CRC32()
    val buffer = ByteArray(BUFFER_SIZE)
    val magic = ByteArray(8)
    var size = 0L
    fun accept(bytes: ByteArray, count: Int) {
        if (size + count > member.size) throw SkinError("total_limit", member.name)
        if (size < magic.size) {
            val copied = minOf(count, magic.size - size.toInt())
            bytes.copyInto(magic, size.toInt(), 0, copied)
        }
        crc.update(bytes, 0, count)
        output?.write(bytes, 0, count)
        size += count
    }
    file.seek(member.dataOffset)
    var remaining = member.compressed
    if (member.method == 0) {
        while (remaining > 0) {
            checkActive()
            val count = minOf(remaining, buffer.size.toLong()).toInt()
            file.readFully(buffer, 0, count)
            accept(buffer, count)
            remaining -= count
        }
    } else {
        val inflater = Inflater(true)
        val inner = ByteArray(BUFFER_SIZE)
        try {
            while (!inflater.finished()) {
                checkActive()
                if (inflater.needsInput() && remaining > 0) {
                    val count = minOf(remaining, inner.size.toLong()).toInt()
                    file.readFully(inner, 0, count)
                    inflater.setInput(inner, 0, count)
                    remaining -= count
                }
                val count = inflater.inflate(buffer)
                if (count == 0 && !inflater.finished() && (!inflater.needsInput() || remaining == 0L)) {
                    throw SkinError("compression", member.name)
                }
                accept(buffer, count)
            }
            if (remaining != 0L || inflater.remaining != 0) throw SkinError("compression", member.name)
        } catch (error: DataFormatException) {
            throw SkinError("compression", member.name, cause = error)
        } finally {
            inflater.end()
        }
    }
    if (size != member.size || crc.value != member.crc) throw SkinError("crc", member.name)
    return output?.toByteArray() ?: magic.copyOf(minOf(size.toInt(), magic.size))
}

private fun isJunk(key: String) = key.split('/').any {
    it in listOf(".ds_store", "thumbs.db", "desktop.ini", "__macosx")
}

private fun isNestedArchiveName(key: String): Boolean {
    val name = key.substringAfterLast('/')
    return name.lastIndexOf('.') > 0 && name.substringAfterLast('.') in setOf(
        "zip", "clickpilotskin", "jar", "apk", "7z", "rar", "tar", "gz", "bz2", "xz", "zst", "tgz",
        "deltaskin", "osk", "wsz", "aseprite-extension",
    )
}

private val nestedHeaders = listOf(
    byteArrayOf(80, 75, 3, 4), byteArrayOf(80, 75, 5, 6), byteArrayOf(80, 75, 7, 8),
    byteArrayOf(55, 122, 0xbc.toByte(), 0xaf.toByte(), 39, 28), byteArrayOf(82, 97, 114, 33, 26, 7),
)

// ZIP's legacy filename encoding is fixed even on Android images without an IBM437 charset.
private const val CP437_HIGH = "ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■ "

private fun decodeCp437(bytes: ByteArray) = buildString(bytes.size) {
    for (byte in bytes) {
        val value = byte.toInt() and 0xff
        append(if (value < 128) value.toChar() else CP437_HIGH[value - 128])
    }
}

private fun looksNested(bytes: ByteArray) = nestedHeaders.any { marker ->
    bytes.size >= marker.size && marker.indices.all { bytes[it] == marker[it] }
}

private fun RandomAccessFile.bytesAt(offset: Long, count: Int): ByteArray {
    val bytes = ByteArray(count)
    seek(offset)
    readFully(bytes)
    return bytes
}

private fun ByteArray.u16le(offset: Int) = u8(offset) or (u8(offset + 1) shl 8)

private fun ByteArray.u32le(offset: Int): Long = u16le(offset).toLong() or (u16le(offset + 2).toLong() shl 16)

private fun ByteArray.u8(offset: Int) = this[offset].toInt() and 0xff

private fun ByteArray.u32be(offset: Int): Long =
    (u8(offset).toLong() shl 24) or (u8(offset + 1).toLong() shl 16) or
        (u8(offset + 2).toLong() shl 8) or u8(offset + 3).toLong()

private val pngSignature = byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10)

private data class PngLayout(val width: Int, val height: Int, val depth: Int, val color: Int, val interlaced: Boolean)

private class PngSanitizer(private val limits: SkinBudgets) {
    fun validate(raw: ByteArray, path: String, slot: SkinSlot, checkActive: () -> Unit): ByteArray {
        fun invalid(): Nothing = throw SkinError("png", path)
        if (raw.size < 33 || !raw.copyOfRange(0, 8).contentEquals(pngSignature)) invalid()
        val clean = ByteArrayOutputStream(minOf(raw.size, BUFFER_SIZE))
        clean.write(pngSignature)
        val decodedChunks = mutableListOf<IntRange>()
        var header: PngLayout? = null
        var paletteEntries = 0
        var transparency = false
        var afterData = false
        var finished = false
        var offset = 8
        var chunkCount = 0
        while (offset < raw.size) {
            if (++chunkCount > 8192) throw SkinError("png_limit", path)
            checkActive()
            if (raw.size - offset < 12) invalid()
            val length = raw.u32be(offset)
            if (length > raw.size - offset - 12) invalid()
            val start = offset + 8
            val end = start + length.toInt()
            val type = raw.copyOfRange(offset + 4, start).toString(Charsets.US_ASCII)
            if (!type.matches(Regex("[A-Za-z]{2}[A-Z][A-Za-z]"))) invalid()
            val crc = CRC32().apply { update(raw, offset + 4, 4 + length.toInt()) }
            if (crc.value != raw.u32be(end)) throw SkinError("crc", path)
            if (offset == 8 && type != "IHDR") invalid()
            if (decodedChunks.isNotEmpty() && type != "IDAT") afterData = true
            when (type) {
                "IHDR" -> {
                    if (header != null || length != 13L) invalid()
                    header = layout(raw, start, path, slot)
                }
                "PLTE" -> {
                    if (afterData || paletteEntries > 0 || transparency ||
                        length !in 3..768 || length % 3 != 0L
                    ) invalid()
                    paletteEntries = length.toInt() / 3
                    val image = header ?: invalid()
                    if (image.color == 3 && paletteEntries > (1 shl image.depth)) invalid()
                }
                "tRNS" -> {
                    if (transparency || afterData) invalid()
                    when (header!!.color) {
                        2 -> if (length != 6L || listOf(0, 2, 4).any {
                                sample(raw, start + it) >= (1 shl header.depth)
                            }) invalid()
                        3 -> if (length !in 1L..paletteEntries.toLong()) invalid()
                        else -> invalid()
                    }
                    transparency = true
                }
                "IDAT" -> {
                    if (afterData || (header!!.color == 3 && paletteEntries == 0)) invalid()
                    decodedChunks += start until end
                }
                "IEND" -> {
                    if (length != 0L || decodedChunks.isEmpty() || end + 4 != raw.size) invalid()
                    finished = true
                }
                "acTL", "fcTL", "fdAT" -> throw SkinError("animated_png", path)
                else -> if (type[0].isUpperCase()) invalid()
            }
            if (type in listOf("IHDR", "PLTE", "tRNS", "IDAT", "IEND")) clean.write(raw, offset, end + 4 - offset)
            // Input samples are interpreted as sRGB. Arbitrary compressed ICC/text is never decoded.
            if (type == "IHDR") writeSrgb(clean)
            offset = end + 4
        }
        if (!finished) invalid()
        checkImageStream(raw, decodedChunks, header!!, paletteEntries, path, checkActive)
        return clean.toByteArray()
    }

    private fun layout(raw: ByteArray, start: Int, path: String, slot: SkinSlot): PngLayout {
        val width = raw.u32be(start)
        val height = raw.u32be(start + 4)
        if (width < 1 || height < 1 || width > limits.pngEdge || height > limits.pngEdge ||
            width * height > limits.pngPixels
        ) throw SkinError("png_limit", path, "${width}×${height}")
        if (width != slot.sourceSize[0].toLong() || height != slot.sourceSize[1].toLong()) {
            throw SkinError("dimensions", path, "${width}×${height}", slot.sourceSize.joinToString("×"))
        }
        val depth = raw.u8(start + 8)
        val color = raw.u8(start + 9)
        val validDepth = when (color) {
            2, 6 -> depth in listOf(8, 16)
            3 -> depth in listOf(1, 2, 4, 8)
            else -> false
        }
        val interlace = raw.u8(start + 12)
        if (!validDepth || raw.u8(start + 10) != 0 || raw.u8(start + 11) != 0 || interlace !in 0..1) {
            throw SkinError("png", path)
        }
        return PngLayout(width.toInt(), height.toInt(), depth, color, interlace != 0)
    }

    private fun writeSrgb(output: ByteArrayOutputStream) {
        val chunk = byteArrayOf(115, 82, 71, 66, 0)
        DataOutputStream(output).apply {
            writeInt(1)
            write(chunk)
            writeInt(CRC32().apply { update(chunk) }.value.toInt())
        }
    }

    private fun sample(bytes: ByteArray, offset: Int) = (bytes.u8(offset) shl 8) or bytes.u8(offset + 1)
}

private data class Pass(val x: Int, val y: Int, val dx: Int, val dy: Int)

private val adam7 = listOf(
    Pass(0, 0, 8, 8), Pass(4, 0, 8, 8), Pass(0, 4, 4, 8), Pass(2, 0, 4, 4),
    Pass(0, 2, 2, 4), Pass(1, 0, 2, 2), Pass(0, 1, 1, 2),
)

private fun checkImageStream(
    raw: ByteArray,
    chunks: List<IntRange>,
    layout: PngLayout,
    paletteEntries: Int,
    path: String,
    checkActive: () -> Unit,
) {
    val channels = when (layout.color) {
        2 -> 3
        6 -> 4
        else -> 1
    }
    val inflater = Inflater()
    fun invalid(): Nothing = throw SkinError("png", path)
    var index = 0
    fun feed() {
        if (!inflater.needsInput()) return
        while (index < chunks.size && chunks[index].isEmpty()) index++
        if (index < chunks.size) {
            val chunk = chunks[index++]
            inflater.setInput(raw, chunk.first, chunk.last - chunk.first + 1)
        }
    }
    try {
        for (pass in if (layout.interlaced) adam7 else listOf(Pass(0, 0, 1, 1))) {
            if (pass.x >= layout.width || pass.y >= layout.height) continue
            val columns = (layout.width - pass.x + pass.dx - 1) / pass.dx
            val rows = (layout.height - pass.y + pass.dy - 1) / pass.dy
            val rowBytes = (columns * channels * layout.depth + 7) / 8
            var row = ByteArray(rowBytes + 1)
            var prior = ByteArray(rowBytes + 1)
            repeat(rows) {
                checkActive()
                var copied = 0
                while (copied < row.size) {
                    feed()
                    val result = inflater.inflate(row, copied, row.size - copied)
                    if (result == 0 && (!inflater.needsInput() || index == chunks.size)) invalid()
                    copied += result
                }
                val filter = row.u8(0)
                if (filter > 4) invalid()
                if (layout.color == 3) {
                    // One byte per filter unit for indexed PNGs, even for packed samples.
                    for (i in 1..rowBytes) {
                        val left = if (i > 1) row.u8(i - 1) else 0
                        val above = prior.u8(i)
                        val upperLeft = if (i > 1) prior.u8(i - 1) else 0
                        row[i] = (row.u8(i) + predict(filter, left, above, upperLeft)).toByte()
                    }
                    for (column in 0 until columns) {
                        val bitOffset = column * layout.depth
                        val shift = 8 - layout.depth - bitOffset % 8
                        val color = (row.u8(1 + bitOffset / 8) ushr shift) and ((1 shl layout.depth) - 1)
                        if (color >= paletteEntries) invalid()
                    }
                    val reusable = prior
                    prior = row
                    row = reusable
                }
            }
        }
        val one = ByteArray(1)
        while (!inflater.finished()) {
            feed()
            if (inflater.inflate(one) != 0) invalid()
            if (!inflater.finished() && (!inflater.needsInput() || index == chunks.size)) invalid()
        }
        if (inflater.remaining != 0 || chunks.drop(index).any { !it.isEmpty() }) invalid()
    } catch (error: DataFormatException) {
        throw SkinError("png", path, cause = error)
    } finally {
        inflater.end()
    }
}

private fun predict(filter: Int, left: Int, above: Int, upperLeft: Int): Int = when (filter) {
    0 -> 0
    1 -> left
    2 -> above
    3 -> (left + above) / 2
    else -> {
        val p = left + above - upperLeft
        val pa = kotlin.math.abs(p - left)
        val pb = kotlin.math.abs(p - above)
        val pc = kotlin.math.abs(p - upperLeft)
        when {
            pa <= pb && pa <= pc -> left
            pb <= pc -> above
            else -> upperLeft
        }
    }
}
