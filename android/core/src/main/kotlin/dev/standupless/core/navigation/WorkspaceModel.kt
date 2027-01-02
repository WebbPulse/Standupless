package dev.standupless.core.navigation

import dev.standupless.api.StanduplessApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.job

/**
 * Everything the app holds of the open workspace.
 *
 * A switch drops it whole, so nothing of one workspace can show up in another. Keep nothing of a
 * workspace anywhere else. What only one screen needs belongs in its [ScreenEntry].
 *
 * @property id the workspace's id.
 * @property api calls the API as the account.
 * @param parent ends the workspace's work when it is cancelled.
 */
public class WorkspaceModel(
    public val id: String,
    public val api: StanduplessApi,
    parent: CoroutineScope,
) {
    private val scope: CoroutineScope =
        CoroutineScope(parent.coroutineContext + SupervisorJob(parent.coroutineContext.job))

    /** Where the person is. */
    public val navigator: Navigator = Navigator(scope)

    /** The teams that the person can open. */
    public val teams: Loader<List<Team>> =
        Loader(scope) { arrangeTeams(api.listTeams(workspaceId = id).teams) }

    /** Ends the workspace's work. */
    internal fun close() {
        scope.cancel()
    }
}
