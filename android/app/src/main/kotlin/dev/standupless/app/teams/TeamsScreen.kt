package dev.standupless.app.teams

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import dev.standupless.app.R
import dev.standupless.app.components.ListRow
import dev.standupless.app.components.LoadedContent
import dev.standupless.app.components.ScreenFrame
import dev.standupless.app.navigation.Place
import dev.standupless.core.navigation.Screen
import dev.standupless.core.navigation.Team

private const val DEEPEST_INDENT: Int = 4

/**
 * The workspace's teams, each with its sub-teams under it.
 *
 * @param place where the screen is.
 */
@Composable
internal fun TeamsScreen(place: Place) {
    ScreenFrame(place, stringResource(R.string.teams)) {
        LoadedContent(
            loader = place.model.teams,
            empty = stringResource(R.string.no_teams),
            isEmpty = List<Team>::isEmpty,
        ) { teams ->
            LazyColumn(Modifier.fillMaxSize()) {
                items(teams, key = Team::id) { team ->
                    ListRow(
                        onClick = { place.model.navigator.open(Screen.TeamIssues(team.id)) },
                    ) {
                        val indent = 16.dp * team.depth.coerceAtMost(DEEPEST_INDENT)
                        Text(team.name, Modifier.weight(1f).padding(start = indent))
                        Text(
                            text = team.keyPrefix,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            style = MaterialTheme.typography.labelMedium,
                        )
                    }
                }
            }
        }
    }
}
