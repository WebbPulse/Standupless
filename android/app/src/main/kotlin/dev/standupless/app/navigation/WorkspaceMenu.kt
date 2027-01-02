package dev.standupless.app.navigation

import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.RadioButton
import androidx.compose.material3.SheetValue
import androidx.compose.material3.Text
import androidx.compose.material3.rememberBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import dev.standupless.app.R
import dev.standupless.app.components.FailureBanner
import dev.standupless.app.components.GroupHeading
import dev.standupless.app.components.ListRow
import dev.standupless.core.navigation.LoadState
import dev.standupless.core.navigation.WebPage
import dev.standupless.core.navigation.Workspace

@OptIn(ExperimentalMaterial3Api::class)
private val sheetSizes: Set<SheetValue> = setOf(SheetValue.Hidden, SheetValue.Expanded)

/**
 * What the workspace menu can do.
 *
 * @property onClose closes the menu.
 * @property onLoad loads the workspaces again.
 * @property onSwitch opens a workspace, given its id.
 * @property onOpenWeb opens a page of the open workspace in the browser.
 * @property onSignOut signs out.
 */
internal class MenuActions(
    val onClose: () -> Unit,
    val onLoad: () -> Unit,
    val onSwitch: (String) -> Unit,
    val onOpenWeb: (WebPage) -> Unit,
    val onSignOut: () -> Unit,
)

/**
 * The menu with the account's workspaces, the pages that are on the web only, and the way out.
 *
 * @param open the workspace that is open.
 * @param workspaces the account's workspaces.
 * @param actions what the menu can do.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun WorkspaceMenu(
    open: Workspace,
    workspaces: LoadState<List<Workspace>>,
    actions: MenuActions,
) {
    ModalBottomSheet(
        onDismissRequest = actions.onClose,
        sheetState = rememberBottomSheetState(SheetValue.Hidden, sheetSizes),
    ) {
        Column(Modifier.verticalScroll(rememberScrollState()).padding(bottom = 16.dp)) {
            workspaces.failure?.let { failure -> FailureBanner(failure, actions.onLoad) }
            GroupHeading(stringResource(R.string.workspaces))
            Column(Modifier.selectableGroup()) {
                workspaces.value.orEmpty().forEach { workspace ->
                    WorkspaceRow(workspace.name, workspace.id == open.id) {
                        actions.onClose()
                        actions.onSwitch(workspace.id)
                    }
                }
            }
            GroupHeading(stringResource(R.string.on_the_web))
            WebPage.entries
                .filter { page -> page != WebPage.INITIATIVES || open.hasInitiatives }
                .forEach { page ->
                    WebRow(stringResource(labelFor(page))) {
                        actions.onClose()
                        actions.onOpenWeb(page)
                    }
                }
            HorizontalDivider(Modifier.padding(vertical = 8.dp))
            ListRow(
                onClick = {
                    actions.onClose()
                    actions.onSignOut()
                },
            ) {
                Text(stringResource(R.string.sign_out), color = MaterialTheme.colorScheme.error)
            }
        }
    }
}

/**
 * One workspace in the menu.
 *
 * @param name the workspace's name.
 * @param isOpen whether the person is in it.
 * @param onClick opens it.
 */
@Composable
private fun WorkspaceRow(name: String, isOpen: Boolean, onClick: () -> Unit) {
    Row(
        modifier =
            Modifier
                .fillMaxWidth()
                .selectable(selected = isOpen, role = Role.RadioButton, onClick = onClick)
                .heightIn(min = 48.dp)
                .padding(horizontal = 16.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(selected = isOpen, onClick = null)
        Text(name, Modifier.weight(1f))
    }
}

/**
 * One page in the menu that opens in the browser.
 *
 * @param name the page's name.
 * @param onClick opens it.
 */
@Composable
private fun WebRow(name: String, onClick: () -> Unit) {
    ListRow(onClick = onClick, clickLabel = stringResource(R.string.open_in_browser)) {
        Text(name, Modifier.weight(1f))
        Icon(
            painter = painterResource(R.drawable.ic_open_web),
            contentDescription = null,
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/**
 * Names a page.
 *
 * @param page the page.
 * @return the name's resource.
 */
@StringRes
private fun labelFor(page: WebPage): Int = when (page) {
    WebPage.INITIATIVES -> R.string.initiatives
    WebPage.ROADMAP -> R.string.roadmap
    WebPage.VIEWS -> R.string.views
    WebPage.SETTINGS -> R.string.settings
}
