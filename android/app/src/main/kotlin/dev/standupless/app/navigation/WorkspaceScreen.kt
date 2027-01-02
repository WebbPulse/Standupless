package dev.standupless.app.navigation

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.ime
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.SaveableStateHolder
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import dev.standupless.app.inbox.InboxScreen
import dev.standupless.app.issue.IssueScreen
import dev.standupless.app.issues.MyIssuesScreen
import dev.standupless.app.issues.TeamIssuesScreen
import dev.standupless.app.projects.ProjectsScreen
import dev.standupless.app.teams.TeamsScreen
import dev.standupless.core.navigation.NavigationState
import dev.standupless.core.navigation.Screen
import dev.standupless.core.navigation.ScreenEntry
import dev.standupless.core.navigation.Tab
import dev.standupless.core.navigation.Workspace
import dev.standupless.core.navigation.WorkspaceModel

private val WIDE: Dp = 600.dp

/**
 * The open workspace: the screen the person is on, and the tabs under or beside it.
 *
 * @param workspace the workspace.
 * @param model what the app holds of it.
 * @param onOpenMenu opens the workspace menu.
 * @param onOpenWeb opens one of the workspace's pages in the browser, given its path.
 */
@Composable
internal fun WorkspaceScreen(
    workspace: Workspace,
    model: WorkspaceModel,
    onOpenMenu: () -> Unit,
    onOpenWeb: (path: List<String>) -> Unit,
) {
    val navigator = model.navigator
    val state by navigator.state.collectAsState()
    val kept = rememberSaveableStateHolder()
    DropClosedScreens(state, kept)
    BackHandler(enabled = state.canGoBack) { navigator.back() }
    val screen: @Composable () -> Unit = {
        kept.SaveableStateProvider(state.current.id) {
            ScreenContent(Place(workspace, model, state.current, onOpenMenu, onOpenWeb))
        }
    }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        if (maxWidth >= WIDE) {
            Row {
                SideTabs(state.tab, navigator::choose)
                VerticalDivider()
                Box(Modifier.weight(1f)) { screen() }
            }
        } else {
            Column {
                Box(Modifier.weight(1f)) { screen() }
                TabsWithoutKeyboard(state.tab, navigator::choose)
            }
        }
    }
}

/**
 * The tabs of a phone, which make room while the keyboard is open.
 *
 * @param open the open tab.
 * @param onChoose opens a tab.
 */
@Composable
private fun TabsWithoutKeyboard(open: Tab, onChoose: (Tab) -> Unit) {
    val keyboard = WindowInsets.ime
    val density = LocalDensity.current
    val isTyping by
        remember(keyboard, density) { derivedStateOf { keyboard.getBottom(density) > 0 } }
    if (!isTyping) {
        HorizontalDivider()
        BottomTabs(open, onChoose)
    }
}

/**
 * Forgets the scroll positions and inputs of screens that the person has left for good.
 *
 * @param state where the person is.
 * @param kept holds what the screens keep.
 */
@Composable
private fun DropClosedScreens(state: NavigationState, kept: SaveableStateHolder) {
    val seen = remember { mutableSetOf<String>() }
    LaunchedEffect(state.stacks) {
        val open = state.stacks.values.flatten().map(ScreenEntry::id).toSet()
        (seen - open).forEach(kept::removeState)
        seen.clear()
        seen += open
    }
}

/**
 * Shows the screen that a person is on.
 *
 * @param place where the person is.
 */
@Composable
private fun ScreenContent(place: Place) {
    when (val screen = place.entry.screen) {
        is Screen.Root ->
            when (screen.tab) {
                Tab.MY_ISSUES -> MyIssuesScreen(place)
                Tab.INBOX -> InboxScreen(place)
                Tab.TEAMS -> TeamsScreen(place)
                Tab.PROJECTS -> ProjectsScreen(place)
            }

        is Screen.TeamIssues -> TeamIssuesScreen(place, screen.teamId)

        is Screen.Issue -> IssueScreen(place, screen.key)
    }
}
