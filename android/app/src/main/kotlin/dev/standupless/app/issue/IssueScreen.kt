package dev.standupless.app.issue

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import dev.standupless.app.R
import dev.standupless.app.components.MessageScreen
import dev.standupless.app.components.ScreenFrame
import dev.standupless.app.navigation.Place

/**
 * One issue.
 *
 * @param place where the screen is.
 * @param key the issue's key, such as `ABC-1`.
 */
@Composable
internal fun IssueScreen(place: Place, key: String) {
    ScreenFrame(place, key) {
        MessageScreen(stringResource(R.string.not_ready))
    }
}
