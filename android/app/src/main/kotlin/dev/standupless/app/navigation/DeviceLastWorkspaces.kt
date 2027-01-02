package dev.standupless.app.navigation

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import dev.standupless.core.navigation.LastWorkspaces

/**
 * Keeps the open workspace of each account in a file of the app. It holds ids and nothing else.
 *
 * @param context the app.
 */
internal class DeviceLastWorkspaces(context: Context) : LastWorkspaces {
    private val ids: SharedPreferences by lazy {
        context.getSharedPreferences("last-workspaces", Context.MODE_PRIVATE)
    }

    override fun find(accountId: String): String? = ids.getString(accountId, null)

    override fun remember(accountId: String, workspaceId: String) {
        ids.edit { putString(accountId, workspaceId) }
    }
}
