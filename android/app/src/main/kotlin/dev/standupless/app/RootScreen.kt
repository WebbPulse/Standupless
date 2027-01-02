package dev.standupless.app

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import dev.standupless.app.components.LoadingScreen
import dev.standupless.app.design.StanduplessTheme
import dev.standupless.app.navigation.AccountScreen
import dev.standupless.core.environment.AppEnvironment

/**
 * What the app does outside its own screens.
 *
 * @property onSignIn opens the sign-in page.
 * @property onOpenWeb opens an address in the browser.
 */
internal class RootActions(val onSignIn: () -> Unit, val onOpenWeb: (address: String) -> Unit)

/**
 * Shows the sign-in screen until somebody is signed in, and then their account.
 *
 * @param environment the environment the build targets.
 * @param app holds who is signed in.
 * @param actions what the app does outside its own screens.
 * @param modifier the modifier for the screen's outer surface.
 */
@Composable
internal fun RootScreen(
    environment: AppEnvironment,
    app: StanduplessApplication,
    actions: RootActions,
    modifier: Modifier = Modifier,
) {
    StanduplessTheme {
        Surface(modifier = modifier.fillMaxSize()) {
            EnvironmentAccess {
                val session by app.sessions.current.collectAsState()
                val account by app.accounts.current.collectAsState()
                val state by app.signIn.state.collectAsState()
                val signedIn = session
                val shown = account?.takeIf { it.id == signedIn?.id }
                if (signedIn == null) {
                    SignInScreen(
                        state = state,
                        onSignIn = actions.onSignIn,
                        onTryAgain = app.signIn::restore,
                        onSignOut = app.signIn::signOut,
                    )
                } else if (shown == null) {
                    LoadingScreen()
                } else {
                    AccountScreen(
                        account = shown,
                        appHost = environment.appHost,
                        onOpenWeb = actions.onOpenWeb,
                        onSignOut = app.signIn::signOut,
                    )
                }
            }
        }
    }
}
