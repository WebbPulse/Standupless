package dev.standupless.app

import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import dev.standupless.core.signin.SignInProblem
import dev.standupless.core.signin.SignInState

/**
 * The screen of somebody who is not signed in.
 *
 * @param state whether the app is working, and what went wrong.
 * @param onSignIn opens the sign-in page.
 * @param onTryAgain reads the stored session again.
 * @param onSignOut tries again to remove the last session from the device.
 * @param modifier the modifier for the screen.
 */
@Composable
internal fun SignInScreen(
    state: SignInState,
    onSignIn: () -> Unit,
    onTryAgain: () -> Unit,
    onSignOut: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier =
            modifier
                .fillMaxSize()
                .safeDrawingPadding()
                .verticalScroll(rememberScrollState())
                .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = stringResource(R.string.app_name),
            modifier = Modifier.semantics { heading() },
            style = MaterialTheme.typography.headlineMedium,
        )
        if (state.isBusy) {
            CircularProgressIndicator()
        } else {
            if (state.isSignOutUnfinished) {
                ProblemText(R.string.problem_sign_out)
                OutlinedButton(onClick = onSignOut) { Text(stringResource(R.string.try_again)) }
            }
            state.problem?.let { problem -> ProblemText(messageFor(problem)) }
            if (state.problem == SignInProblem.NOT_READ) {
                OutlinedButton(onClick = onTryAgain) { Text(stringResource(R.string.try_again)) }
            }
            Button(onClick = onSignIn) { Text(stringResource(R.string.sign_in)) }
        }
    }
}

/**
 * Says what went wrong, also to somebody who cannot see it.
 *
 * @param text the text's resource.
 */
@Composable
private fun ProblemText(@StringRes text: Int) {
    Text(
        text = stringResource(text),
        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        color = MaterialTheme.colorScheme.error,
        textAlign = TextAlign.Center,
    )
}

/**
 * Finds what to tell the person.
 *
 * @param problem what went wrong.
 * @return the text's resource.
 */
@StringRes
private fun messageFor(problem: SignInProblem): Int = when (problem) {
    SignInProblem.NOT_READ -> R.string.problem_not_read
    SignInProblem.NO_BROWSER -> R.string.problem_no_browser
    SignInProblem.OFFLINE -> R.string.problem_offline
    SignInProblem.SERVER -> R.string.problem_server
    SignInProblem.EXPIRED -> R.string.problem_expired
    SignInProblem.NOT_SAVED -> R.string.problem_not_saved
}
