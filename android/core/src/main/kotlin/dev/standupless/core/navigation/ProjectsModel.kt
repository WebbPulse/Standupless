package dev.standupless.core.navigation

import dev.standupless.api.StanduplessApi
import dev.standupless.api.model.ProjectRead
import dev.standupless.api.model.ProjectReadStatus
import kotlinx.coroutines.CoroutineScope

private const val PAGE: Long = 100

/**
 * A project as the list of projects shows it.
 *
 * @property id the project's id.
 * @property name the project's name.
 * @property status how far it is. The API may add values that the app does not know.
 */
public data class Project(val id: String, val name: String, val status: ProjectReadStatus)

/**
 * The list of projects, for as long as its screen is open.
 *
 * @param workspaceId the workspace's id.
 * @param api calls the API as the account.
 * @param scope ends the loads with the screen.
 */
public class ProjectsModel(
    private val workspaceId: String,
    private val api: StanduplessApi,
    scope: CoroutineScope,
) {
    /** The workspace's projects, in the API's order. */
    public val projects: Loader<List<Project>> = Loader(scope, ::fetchAll)

    /**
     * Gets every page of the list.
     *
     * @return the projects.
     */
    private suspend fun fetchAll(): List<Project> {
        val found = mutableListOf<ProjectRead>()
        var cursor: String? = null
        do {
            val page = api.listProjects(workspaceId = workspaceId, cursor = cursor, limit = PAGE)
            found += page.projects
            cursor = page.nextCursor
        } while (cursor != null)
        return found.map { project -> Project(project.projectId, project.name, project.status) }
    }
}
