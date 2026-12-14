package com.clickpilot.mobile

import android.app.Activity
import androidx.activity.ComponentActivity
import android.app.LocaleManager
import android.content.Context
import android.content.res.Configuration
import android.os.Build
import android.os.LocaleList
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.clickpilot.mobile.skin.SkinOutlinedButton
import com.clickpilot.mobile.skin.SkinRadio
import com.clickpilot.mobile.skin.readable
import com.clickpilot.mobile.skin.skinBackground
import com.clickpilot.mobile.skin.skinStateImage

internal object AppLanguage {
    private const val STORE = "app_language"
    private const val TAG = "tag"

    fun selection(context: Context): String =
        if (Build.VERSION.SDK_INT >= 33) {
            val locale = requireNotNull(context.getSystemService(LocaleManager::class.java)).applicationLocales.get(0)
            when (locale?.language) {
                "zh" -> "zh-Hans"
                "en" -> "en"
                else -> ""
            }
        } else context.getSharedPreferences(STORE, Context.MODE_PRIVATE).getString(TAG, "").orEmpty()

    fun localizedContext(base: Context): Context {
        if (Build.VERSION.SDK_INT >= 33) return base
        val tag = selection(base)
        if (tag.isEmpty()) return base
        val config = Configuration(base.resources.configuration)
        config.setLocales(LocaleList.forLanguageTags(tag))
        return base.createConfigurationContext(config)
    }

    fun select(activity: Activity, tag: String) {
        if (tag == selection(activity)) return
        if (Build.VERSION.SDK_INT >= 33) {
            requireNotNull(activity.getSystemService(LocaleManager::class.java)).applicationLocales = LocaleList.forLanguageTags(tag)
        } else {
            activity.getSharedPreferences(STORE, Context.MODE_PRIVATE).edit().putString(TAG, tag).apply()
            activity.recreate()
        }
    }
}

@Composable
internal fun LanguageSettings(activity: ComponentActivity) {
    val labels = mapOf("" to R.string.language_system, "zh-Hans" to R.string.language_zh, "en" to R.string.language_en)
    var selected by remember(activity) { mutableStateOf(AppLanguage.selection(activity)) }
    var expanded by remember { mutableStateOf(false) }
    DisposableEffect(activity) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) selected = AppLanguage.selection(activity)
        }
        activity.lifecycle.addObserver(observer)
        onDispose { activity.lifecycle.removeObserver(observer) }
    }
    val palette = MaterialTheme.colorScheme
    Surface(
        Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        color = palette.surface,
        border = BorderStroke(1.dp, palette.outlineVariant),
    ) {
        Row(
            Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(stringResource(R.string.language_title), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
            Box(Modifier.weight(1.25f)) {
                SkinOutlinedButton(
                    onClick = { expanded = true },
                    modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
                    shape = RoundedCornerShape(8.dp),
                    border = BorderStroke(1.dp, palette.outlineVariant),
                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp),
                ) {
                    Text(stringResource(labels[selected] ?: R.string.language_system), textAlign = TextAlign.Center)
                }
                DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }, containerColor = palette.surface) {
                    Column(Modifier.selectableGroup()) {
                        for ((tag, label) in labels) {
                            val art = skinStateImage("controls/list", if (selected == tag) "selected" else "normal")
                            Row(
                                Modifier.fillMaxWidth().heightIn(min = 48.dp)
                                    .selectable(selected == tag, role = Role.RadioButton, onClick = {
                                        expanded = false
                                        AppLanguage.select(activity, tag)
                                        selected = tag
                                    }).skinBackground(art).padding(end = 12.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                SkinRadio(selected == tag)
                                Text(stringResource(label), Modifier.readable(art != null, palette.surface))
                            }
                        }
                    }
                }
            }
        }
    }
}
