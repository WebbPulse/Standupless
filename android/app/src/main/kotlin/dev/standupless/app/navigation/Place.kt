package dev.standupless.app.navigation

import androidx.compose.runtime.Immutable
import dev.standupless.core.navigation.ScreenEntry
import dev.standupless.core.navigation.Workspace
import dev.standupless.core.navigation.WorkspaceModel

/**
 * Where a screen is, and everything it may use. Every screen in a workspace gets one.
 *
 * @property workspace the workspace that is open.
 * @property model what the app holds of the workspace, with the API client and the navigator.
 * @property entry the visit, which keeps the screen's own model.
 * @property onOpenMenu opens the workspace menu.
 * @property onOpenWeb opens one of the workspace's pages in the browser, given its path. Do not
 * give it an issue, because Android could open that in this app again.
 */
@Immutable
internal class Place(
    val workspace: Workspace,
    val model: WorkspaceModel,
    val entry: ScreenEntry,
    val onOpenMenu: () -> Unit,
    val onOpenWeb: (path: List<String>) -> Unit,
)
