package com.clickpilot.mobile

import org.json.JSONObject

/** Shared action catalog loader. Windows already rejects a catalog whose version is not 1. */
internal object ActionCatalog {
    const val VERSION = 1

    fun load(text: String): List<JSONObject> {
        val root = JSONObject(text)
        require(root.getInt("version") == VERSION) { "invalid_action_catalog" }
        val actions = root.getJSONArray("actions")
        return List(actions.length()) { index -> actions.getJSONObject(index) }
    }

    fun ids(text: String): Set<String> = load(text).map { it.getString("id") }.toSet()
}
