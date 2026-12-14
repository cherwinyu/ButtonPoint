package com.clickpilot.mobile.control

/** A/B/C migration. The old selected slot is not an active control grant. */
object ComputerStore {
    const val CAPACITY = 8
    private val address = Regex("(?:[0-9A-F]{2}:){5}[0-9A-F]{2}")
    private val wireId = Regex("[0-9A-F]{12}")

    internal fun computerId(value: String): String? {
        val normalized = value.uppercase()
        return when {
            wireId.matches(normalized) -> normalized
            address.matches(normalized) -> normalized.replace(":", "")
            else -> null
        }
    }

    data class Computer(
        val address: String,
        val alias: String,
        val order: Int,
        val sendWithCtrl: Boolean,
    )

    data class Migration(
        val computers: List<Computer>,
        val backupJson: String,
        val computersJson: String,
        val wrote: Boolean,
        val skipped: List<String>,
    )

    fun migrate(legacy: Map<String, String>, existingJson: String?): Migration {
        if (!existingJson.isNullOrBlank()) {
            val parsed = parseExisting(existingJson)
            if (parsed != null) {
                return Migration(parsed, "", existingJson, wrote = false, skipped = emptyList())
            }
            return Migration(emptyList(), existingJson, existingJson, wrote = false, skipped = listOf("corrupt"))
        }
        val sendWithCtrl = legacy["sendWithCtrl"] == "true"
        val selected = legacy["selected"]?.toIntOrNull()
        val skipped = mutableListOf<String>()
        val found = mutableListOf<Computer>()
        for (slot in 0..2) {
            val raw = legacy["address$slot"].orEmpty().trim().uppercase()
            if (raw.isEmpty()) continue
            if (!address.matches(raw)) {
                skipped += "address$slot"
                continue
            }
            found += Computer(raw, legacy["name$slot"].orEmpty(), slot, sendWithCtrl)
        }
        val merged = found.groupBy { it.address }.map { (key, rows) ->
            val order = rows.minOf { it.order }
            val selectedAlias = rows.firstOrNull { it.order == selected && it.alias.isNotEmpty() }?.alias
            val alias = selectedAlias ?: rows.firstOrNull { it.alias.isNotEmpty() }?.alias.orEmpty()
            Computer(key, alias, order, sendWithCtrl)
        }.sortedBy { it.order }
        return Migration(merged, encodeObject(legacy), encode(merged), wrote = true, skipped = skipped)
    }

    private fun parseExisting(json: String): List<Computer>? {
        val root = Json.parse(json) as? Map<*, *> ?: return null
        if (root.keys != setOf("schema", "computers")) return null
        if (root["schema"] != 2) return null
        val rows = root["computers"] as? List<*> ?: return null
        return rows.map { item ->
            val fields = item as? Map<*, *> ?: return null
            if (fields.keys != setOf("address", "alias", "order", "sendWithCtrl")) return null
            val key = fields["address"] as? String ?: return null
            val alias = fields["alias"] as? String ?: return null
            val order = fields["order"] as? Int ?: return null
            val sendWithCtrl = fields["sendWithCtrl"] as? Boolean ?: return null
            if (!address.matches(key)) return null
            Computer(key, alias, order, sendWithCtrl)
        }
    }

    fun read(json: String): List<Computer> = parseExisting(json) ?: throw IllegalArgumentException("schema")

    fun accept(previous: String?, incoming: String): String? = try {
        encode(read(incoming))
    } catch (_: IllegalArgumentException) {
        previous
    }

    fun remove(current: List<Computer>, rawAddress: String): List<Computer> {
        val key = rawAddress.trim().uppercase()
        return current.filterNot { it.address == key }
    }

    fun add(current: List<Computer>, rawAddress: String, alias: String): List<Computer> {
        val key = rawAddress.trim().uppercase()
        require(address.matches(key))
        if (current.any { it.address == key }) return current
        require(current.size < CAPACITY) { "capacity_exceeded" }
        val order = (current.maxOfOrNull { it.order } ?: -1) + 1
        return current + Computer(key, alias, order, current.firstOrNull()?.sendWithCtrl == true)
    }

    fun rename(current: List<Computer>, rawAddress: String, alias: String): List<Computer> {
        val key = rawAddress.trim().uppercase()
        return current.map { if (it.address == key) it.copy(alias = alias) else it }
    }

    fun changeAddress(current: List<Computer>, rawFrom: String, rawTo: String): List<Computer> {
        val from = rawFrom.trim().uppercase()
        val to = rawTo.trim().uppercase()
        require(address.matches(to))
        require(from == to || current.none { it.address == to }) { "duplicate_computer" }
        return current.map { if (it.address == from) it.copy(address = to) else it }
    }

    fun setSendWithCtrl(current: List<Computer>, address: String, enabled: Boolean): List<Computer> {
        val id = computerId(address) ?: return current
        return current.map {
            if (computerId(it.address) == id) it.copy(sendWithCtrl = enabled) else it
        }
    }

    fun upsertSlot(current: List<Computer>, index: Int, name: String, rawAddress: String): List<Computer> {
        val key = rawAddress.trim().uppercase()
        require(address.matches(key))
        val kept = current.filter { it.order != index && it.address != key }
        return (kept + Computer(key, name, index, current.firstOrNull()?.sendWithCtrl == true)).sortedBy { it.order }
    }

    fun save(current: List<Computer>): String = encode(current)

    fun restore(backupJson: String): Migration {
        val values = mutableMapOf<String, String>()
        Regex(""""((?:\\.|[^"\\])*)":"((?:\\.|[^"\\])*)"""").findAll(backupJson).forEach { match ->
            values[unescape(match.groupValues[1])] = unescape(match.groupValues[2])
        }
        return migrate(values, null)
    }

    private fun encode(computers: List<Computer>): String {
        val rows = computers.joinToString(",") { computer ->
            """{"address":${quote(computer.address)},"alias":${quote(computer.alias)},"order":${computer.order},"sendWithCtrl":${computer.sendWithCtrl}}"""
        }
        return """{"schema":2,"computers":[$rows]}"""
    }

    private fun encodeObject(values: Map<String, String>): String =
        values.entries.joinToString(prefix = "{", postfix = "}") { (key, value) ->
            "${quote(key)}:${quote(value)}"
        }

    private fun quote(value: String): String = buildString {
        append('"')
        value.forEach { character ->
            when (character) {
                '\\', '"' -> append('\\').append(character)
                '\b' -> append("\\b")
                '\u000C' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (character.code < 0x20) {
                    append("\\u")
                    append(character.code.toString(16).padStart(4, '0'))
                } else {
                    append(character)
                }
            }
        }
        append('"')
    }

    private fun unescape(value: String): String = value.replace("\\\"", "\"").replace("\\\\", "\\")

    private object Json {
        fun parse(text: String): Any? = Parser(text).parse()

        private class Parser(val text: String) {
            private var index = 0

            fun parse(): Any? {
                val value = value() ?: return null
                skip()
                return if (index == text.length) value else null
            }

            private fun value(): Any? {
                skip()
                if (index >= text.length) return null
                return when (text[index]) {
                    '{' -> obj()
                    '[' -> array()
                    '"' -> string()
                    't' -> literal("true", true)
                    'f' -> literal("false", false)
                    'n' -> literal("null", null)
                    else -> number()
                }
            }

            private fun obj(): Map<String, Any?>? {
                index++
                val fields = linkedMapOf<String, Any?>()
                skip()
                if (index < text.length && text[index] == '}') {
                    index++
                    return fields
                }
                while (index < text.length) {
                    skip()
                    val key = string() ?: return null
                    skip()
                    if (index >= text.length || text[index] != ':') return null
                    index++
                    fields[key] = value() ?: return null
                    skip()
                    if (index >= text.length) return null
                    when (text[index]) {
                        ',' -> index++
                        '}' -> {
                            index++
                            return fields
                        }
                        else -> return null
                    }
                }
                return null
            }

            private fun array(): List<Any?>? {
                index++
                val rows = mutableListOf<Any?>()
                skip()
                if (index < text.length && text[index] == ']') {
                    index++
                    return rows
                }
                while (index < text.length) {
                    rows += value() ?: return null
                    skip()
                    if (index >= text.length) return null
                    when (text[index]) {
                        ',' -> index++
                        ']' -> {
                            index++
                            return rows
                        }
                        else -> return null
                    }
                }
                return null
            }

            private fun string(): String? {
                if (index >= text.length || text[index] != '"') return null
                index++
                val out = StringBuilder()
                while (index < text.length) {
                    val character = text[index++]
                    if (character == '"') return out.toString()
                    if (character != '\\') {
                        if (character.code < 0x20) return null
                        out.append(character)
                        continue
                    }
                    if (index >= text.length) return null
                    when (val escaped = text[index++]) {
                        '"', '\\', '/' -> out.append(escaped)
                        'b' -> out.append('\b')
                        'f' -> out.append('\u000C')
                        'n' -> out.append('\n')
                        'r' -> out.append('\r')
                        't' -> out.append('\t')
                        'u' -> {
                            if (index + 4 > text.length) return null
                            val hex = text.substring(index, index + 4)
                            index += 4
                            if (!hex.all { it.isDigit() || it.lowercaseChar() in 'a'..'f' }) return null
                            out.append(hex.toInt(16).toChar())
                        }
                        else -> return null
                    }
                }
                return null
            }

            private fun number(): Any? {
                val start = index
                if (text[index] == '-') index++
                if (index >= text.length || !text[index].isDigit()) return null
                if (text[index] == '0') {
                    index++
                    if (index < text.length && text[index].isDigit()) return null
                } else {
                    while (index < text.length && text[index].isDigit()) index++
                }
                val integer = text.substring(start, index)
                if (index < text.length && (text[index] == '.' || text[index] == 'e' || text[index] == 'E')) {
                    index++
                    if (text[index - 1] != '.' && index < text.length && (text[index] == '+' || text[index] == '-')) index++
                    if (index >= text.length || !text[index].isDigit()) return null
                    while (index < text.length && text[index].isDigit()) index++
                    return text.substring(start, index).toDoubleOrNull()
                }
                return integer.toIntOrNull()
            }

            private fun literal(token: String, value: Any?): Any? {
                if (!text.startsWith(token, index)) return null
                index += token.length
                return value
            }

            private fun skip() {
                while (index < text.length && text[index].isWhitespace()) index++
            }
        }
    }
}
