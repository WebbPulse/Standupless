package dev.standupless.app

import androidx.compose.runtime.Composable
import dev.standupless.api.ExtraCookies

/** Production is open to everyone, so its requests carry no extra cookies. */
internal val accessCookies: ExtraCookies = ExtraCookies { null }

/**
 * Shows the app, because nothing stands in front of production.
 *
 * @param content the app.
 */
@Composable
internal fun EnvironmentAccess(content: @Composable () -> Unit) {
    content()
}
