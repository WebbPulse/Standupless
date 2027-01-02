package dev.standupless.app.inbox

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import dev.standupless.app.R
import dev.standupless.app.components.MessageScreen
import dev.standupless.app.components.ScreenFrame
import dev.standupless.app.navigation.Place

/**
 * The person's notifications.
 *
 * @param place where the screen is.
 */
@Composable
internal fun InboxScreen(place: Place) {
    ScreenFrame(place, stringResource(R.string.inbox)) {
        MessageScreen(stringResource(R.string.not_ready))
    }
}
