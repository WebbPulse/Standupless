package dev.standupless.app.projects

import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import dev.standupless.api.model.ProjectReadStatus
import dev.standupless.app.R
import dev.standupless.app.components.ListRow
import dev.standupless.app.components.LoadedContent
import dev.standupless.app.components.ScreenFrame
import dev.standupless.app.navigation.Place
import dev.standupless.core.navigation.Project
import dev.standupless.core.navigation.ProjectsModel

/**
 * The workspace's projects. A tap opens one on the web.
 *
 * @param place where the screen is.
 */
@Composable
internal fun ProjectsScreen(place: Place) {
    val model =
        place.entry.keep { scope -> ProjectsModel(place.workspace.id, place.model.api, scope) }
    ScreenFrame(place, stringResource(R.string.projects)) {
        LoadedContent(
            loader = model.projects,
            empty = stringResource(R.string.no_projects),
            isEmpty = List<Project>::isEmpty,
        ) { projects ->
            LazyColumn(Modifier.fillMaxSize()) {
                items(projects, key = Project::id) { project ->
                    ProjectRow(project) { place.onOpenWeb(listOf("projects", project.id)) }
                }
            }
        }
    }
}

/**
 * One project in the list.
 *
 * @param project the project.
 * @param onClick opens it.
 */
@Composable
private fun ProjectRow(project: Project, onClick: () -> Unit) {
    ListRow(onClick = onClick, clickLabel = stringResource(R.string.open_in_browser)) {
        Column(Modifier.weight(1f)) {
            Text(project.name)
            labelFor(project.status)?.let { label ->
                Text(
                    text = stringResource(label),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
        Icon(
            painter = painterResource(R.drawable.ic_open_web),
            contentDescription = null,
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/**
 * Names a project's status.
 *
 * @param status the status.
 * @return the name's resource, or `null` for one that the app does not know.
 */
@StringRes
private fun labelFor(status: ProjectReadStatus): Int? = when (status) {
    ProjectReadStatus.BACKLOG -> R.string.project_backlog
    ProjectReadStatus.PLANNED -> R.string.project_planned
    ProjectReadStatus.IN_PROGRESS -> R.string.project_in_progress
    ProjectReadStatus.PAUSED -> R.string.project_paused
    ProjectReadStatus.COMPLETED -> R.string.project_completed
    ProjectReadStatus.CANCELED -> R.string.project_canceled
    else -> null
}
