package dev.standupless.app.navigation

import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import dev.standupless.app.R
import dev.standupless.app.components.FailureScreen
import dev.standupless.app.components.LoadingScreen
import dev.standupless.app.components.MessageScreen
import dev.standupless.app.components.TopBar
import dev.standupless.app.components.WorkspaceButton
import dev.standupless.core.navigation.AccountModel
import dev.standupless.core.navigation.LoadState
import dev.standupless.core.navigation.Workspace
import dev.standupless.core.navigation.WorkspaceBlock
import dev.standupless.core.navigation.webAddress

/**
 * Everything that a signed-in person sees.
 *
 * @param account the account.
 * @param appHost the web app's host.
 * @param onOpenWeb opens an address in the browser.
 * @param onSignOut signs out.
 */
@Composable
internal fun AccountScreen(
    account: AccountModel,
    appHost: String,
    onOpenWeb: (address: String) -> Unit,
    onSignOut: () -> Unit,
) {
    val state by account.state.collectAsState()
    var isMenuOpen by rememberSaveable { mutableStateOf(false) }
    val open = state.open
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        val workspace = open?.workspace
        val model = open?.model
        if (workspace == null) {
            NoWorkspaceScreen(state.workspaces, account::load, onSignOut)
        } else if (model == null) {
            BlockedScreen(workspace, account::load) { isMenuOpen = true }
        } else {
            key(model) {
                WorkspaceScreen(workspace, model, { isMenuOpen = true }) { path ->
                    onOpenWeb(webAddress(appHost, workspace.slug, *path.toTypedArray()))
                }
            }
        }
    }
    if (open != null && isMenuOpen) {
        LaunchedEffect(account) { account.load() }
        WorkspaceMenu(
            open = open.workspace,
            workspaces = state.workspaces,
            actions =
                MenuActions(
                    onClose = { isMenuOpen = false },
                    onLoad = account::load,
                    onSwitch = account::switchTo,
                    onOpenWeb = { page ->
                        onOpenWeb(webAddress(appHost, open.workspace.slug, page))
                    },
                    onSignOut = onSignOut,
                ),
        )
    }
}

/**
 * What the person sees while no workspace is open. There is always a way out of the account.
 *
 * @param workspaces what is known about the account's workspaces.
 * @param onLoad loads them again.
 * @param onSignOut signs out.
 */
@Composable
private fun NoWorkspaceScreen(
    workspaces: LoadState<List<Workspace>>,
    onLoad: () -> Unit,
    onSignOut: () -> Unit,
) {
    val failure = workspaces.failure
    val signOut: @Composable () -> Unit = {
        TextButton(onClick = onSignOut) { Text(stringResource(R.string.sign_out)) }
    }
    if (workspaces.isLoading || (failure == null && workspaces.value == null)) {
        LoadingScreen()
    } else if (failure != null) {
        FailureScreen(failure, onLoad) { signOut() }
    } else {
        MessageScreen(stringResource(R.string.no_workspaces)) {
            Button(onClick = onLoad) { Text(stringResource(R.string.check_again)) }
            signOut()
        }
    }
}

/**
 * Says why the open workspace refuses the sign-in.
 *
 * @param workspace the workspace.
 * @param onLoad asks again.
 * @param onOpenMenu opens the workspace menu.
 */
@Composable
private fun BlockedScreen(workspace: Workspace, onLoad: () -> Unit, onOpenMenu: () -> Unit) {
    Column(Modifier.fillMaxSize()) {
        TopBar(workspace.name, subtitle = null) { WorkspaceButton(workspace, onOpenMenu) }
        MessageScreen(stringResource(messageFor(workspace.block)), Modifier.weight(1f)) {
            Button(onClick = onLoad) { Text(stringResource(R.string.check_again)) }
            OutlinedButton(onClick = onOpenMenu) { Text(stringResource(R.string.switch_workspace)) }
        }
    }
}

/**
 * Finds what to tell the person.
 *
 * @param block why the workspace refuses the sign-in.
 * @return the text's resource.
 */
@StringRes
private fun messageFor(block: WorkspaceBlock?): Int = when (block) {
    WorkspaceBlock.TWO_FACTOR -> R.string.blocked_two_factor
    WorkspaceBlock.SINGLE_SIGN_ON -> R.string.blocked_single_sign_on
    WorkspaceBlock.SIGN_IN_METHOD, null -> R.string.blocked_sign_in_method
}
