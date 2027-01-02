package dev.standupless.app

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import dev.standupless.core.environment.AppEnvironment
import dev.standupless.core.session.SignedInSession
import dev.standupless.core.signin.SignInState
import kotlinx.coroutines.flow.StateFlow

/**
 * Shows the sign-in screen until somebody is signed in.
 *
 * @param environment the environment the build targets.
 * @param sessions the session under way, if any.
 * @param signIn what the sign-in screen shows.
 * @param onSignIn opens the sign-in page.
 * @param onTryAgain reads the stored session again.
 * @param modifier the modifier for the screen's outer surface.
 */
@Composable
internal fun RootScreen(
    environment: AppEnvironment,
    sessions: StateFlow<SignedInSession?>,
    signIn: StateFlow<SignInState>,
    onSignIn: () -> Unit,
    onTryAgain: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = if (isSystemInDarkTheme()) darkColorScheme() else lightColorScheme()
    MaterialTheme(colorScheme = colors) {
        Surface(modifier = modifier.fillMaxSize()) {
            EnvironmentAccess {
                val session by sessions.collectAsState()
                val state by signIn.collectAsState()
                if (session == null) {
                    SignInScreen(state = state, onSignIn = onSignIn, onTryAgain = onTryAgain)
                } else {
                    SignedInScreen(environment = environment)
                }
            }
        }
    }
}

/**
 * A placeholder that shows which build is running until the workspaces replace it.
 *
 * @param environment the environment the build targets.
 * @param modifier the modifier for the screen.
 */
@Composable
private fun SignedInScreen(environment: AppEnvironment, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier.fillMaxSize(),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = stringResource(R.string.app_name),
            style = MaterialTheme.typography.headlineMedium,
        )
        Text(text = environment.apiHost, style = MaterialTheme.typography.bodyMedium)
    }
}
