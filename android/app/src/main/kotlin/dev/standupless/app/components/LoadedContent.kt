package dev.standupless.app.components

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import dev.standupless.core.navigation.LoadState
import dev.standupless.core.navigation.Loader
import kotlin.time.Duration
import kotlin.time.Duration.Companion.milliseconds
import kotlinx.coroutines.delay

private val SHORTEST_REFRESH: Duration = 500.milliseconds

/**
 * Shows what a loader has, and loads it when the screen opens and when the person pulls down.
 *
 * @param T what is loaded.
 * @param loader loads it.
 * @param empty what to say when there is nothing in it.
 * @param isEmpty tells whether there is nothing in it.
 * @param modifier the modifier for the content.
 * @param content shows it. It has to scroll, or pulling down does nothing.
 */
@Composable
internal fun <T : Any> LoadedContent(
    loader: Loader<T>,
    empty: String,
    isEmpty: (T) -> Boolean,
    modifier: Modifier = Modifier,
    content: @Composable (T) -> Unit,
) {
    val state by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.load() }
    LoadedContent(state, loader::load, empty, isEmpty, modifier, content)
}

/**
 * Shows the loading, failed, empty or loaded state of a screen.
 *
 * Older content stays on the screen while it loads again, also when that fails.
 *
 * @param T what is loaded.
 * @param state what is known about it.
 * @param onLoad loads it again.
 * @param empty what to say when there is nothing in it.
 * @param isEmpty tells whether there is nothing in it.
 * @param modifier the modifier for the content.
 * @param content shows it. It has to scroll, or pulling down does nothing.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun <T : Any> LoadedContent(
    state: LoadState<T>,
    onLoad: () -> Unit,
    empty: String,
    isEmpty: (T) -> Boolean,
    modifier: Modifier = Modifier,
    content: @Composable (T) -> Unit,
) {
    val value = state.value
    val failure = state.failure
    if (value == null && failure == null) {
        LoadingScreen(modifier)
        return
    }
    var isPulled by remember { mutableStateOf(false) }
    LaunchedEffect(isPulled) {
        if (isPulled) {
            delay(SHORTEST_REFRESH)
            isPulled = false
        }
    }
    PullToRefreshBox(
        isRefreshing = state.isLoading || isPulled,
        onRefresh = {
            isPulled = true
            onLoad()
        },
        modifier = modifier.fillMaxSize(),
    ) {
        Column {
            if (value != null && failure != null) FailureBanner(failure, onLoad)
            Box(Modifier.weight(1f)) {
                when {
                    value == null -> failure?.let { FailureScreen(it, onLoad) }
                    isEmpty(value) -> MessageScreen(empty)
                    else -> content(value)
                }
            }
        }
    }
}
