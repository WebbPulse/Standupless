package dev.standupless.app.issues

import androidx.compose.foundation.layout.Box
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import dev.standupless.app.R
import dev.standupless.app.components.MessageScreen
import dev.standupless.app.components.ScreenFrame
import dev.standupless.app.navigation.Place
import dev.standupless.core.navigation.Team

/**
 * The issues of a team.
 *
 * @param place where the screen is.
 * @param teamId the team's id.
 */
@Composable
internal fun TeamIssuesScreen(place: Place, teamId: String) {
    val teams by place.model.teams.state.collectAsState()
    LaunchedEffect(place.model) { if (teams.value == null) place.model.teams.load() }
    val team = teams.value?.find { it.id == teamId }
    ScreenFrame(
        place = place,
        title = team?.name.orEmpty(),
        actions = { if (team != null) TeamMenu(place, team) },
    ) {
        MessageScreen(stringResource(R.string.not_ready))
    }
}

/**
 * The button with the team's pages that are on the web only.
 *
 * @param place where the screen is.
 * @param team the team.
 */
@Composable
private fun TeamMenu(place: Place, team: Team) {
    var isOpen by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { isOpen = true }) {
            Icon(painterResource(R.drawable.ic_more), stringResource(R.string.team_menu))
        }
        DropdownMenu(expanded = isOpen, onDismissRequest = { isOpen = false }) {
            val open = { page: String ->
                isOpen = false
                place.onOpenWeb(listOf("team", team.keyPrefix, page))
            }
            DropdownMenuItem(
                text = { Text(stringResource(R.string.cycles)) },
                onClick = { open("cycles") },
            )
            if (place.workspace.hasDocuments) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.documents)) },
                    onClick = { open("documents") },
                )
            }
        }
    }
}
