package dev.standupless.app.components

import androidx.annotation.StringRes
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import dev.standupless.app.R
import dev.standupless.core.navigation.LoadFailure

/**
 * Fills a screen while there is nothing to show yet.
 *
 * @param modifier the modifier for the screen.
 */
@Composable
internal fun LoadingScreen(modifier: Modifier = Modifier) {
    val label = stringResource(R.string.loading)
    Box(modifier = modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        CircularProgressIndicator(Modifier.semantics { contentDescription = label })
    }
}

/**
 * Fills a screen with a text, for when there is nothing else to show.
 *
 * It scrolls, so that large text fits and pulling down refreshes.
 *
 * @param text what to say.
 * @param modifier the modifier for the screen.
 * @param actions the buttons under the text, if any.
 */
@Composable
internal fun MessageScreen(
    text: String,
    modifier: Modifier = Modifier,
    actions: @Composable ColumnScope.() -> Unit = {},
) {
    Column(
        modifier = modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = text,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyLarge,
            textAlign = TextAlign.Center,
        )
        actions()
    }
}

/**
 * Fills a screen that could not be loaded.
 *
 * @param failure why not.
 * @param onTryAgain loads it again.
 * @param modifier the modifier for the screen.
 * @param actions more buttons under the one for trying again, if any.
 */
@Composable
internal fun FailureScreen(
    failure: LoadFailure,
    onTryAgain: () -> Unit,
    modifier: Modifier = Modifier,
    actions: @Composable ColumnScope.() -> Unit = {},
) {
    MessageScreen(text = stringResource(messageFor(failure)), modifier = modifier) {
        OutlinedButton(onClick = onTryAgain) { Text(stringResource(R.string.try_again)) }
        actions()
    }
}

/**
 * Says above older content that it could not be loaded again.
 *
 * @param failure why not.
 * @param onTryAgain loads it again.
 * @param modifier the modifier for the banner.
 */
@Composable
internal fun FailureBanner(
    failure: LoadFailure,
    onTryAgain: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier =
            modifier
                .fillMaxWidth()
                .background(MaterialTheme.colorScheme.errorContainer)
                .padding(start = 16.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = stringResource(messageFor(failure)),
            modifier =
                Modifier
                    .weight(1f)
                    .padding(vertical = 8.dp)
                    .semantics { liveRegion = LiveRegionMode.Polite },
            color = MaterialTheme.colorScheme.onSurface,
            style = MaterialTheme.typography.bodySmall,
        )
        TextButton(onClick = onTryAgain) { Text(stringResource(R.string.try_again)) }
    }
}

/**
 * Finds what to tell the person.
 *
 * @param failure why a load did not work.
 * @return the text's resource.
 */
@StringRes
private fun messageFor(failure: LoadFailure): Int = when (failure) {
    LoadFailure.OFFLINE -> R.string.failure_offline
    LoadFailure.SERVER -> R.string.failure_server
}
