package dev.standupless.app.issues

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import dev.standupless.app.R
import dev.standupless.app.components.MessageScreen
import dev.standupless.app.components.ScreenFrame
import dev.standupless.app.navigation.Place

/**
 * The issues assigned to the person.
 *
 * @param place where the screen is.
 */
@Composable
internal fun MyIssuesScreen(place: Place) {
    ScreenFrame(place, stringResource(R.string.my_issues)) {
        MessageScreen(stringResource(R.string.not_ready))
    }
}
