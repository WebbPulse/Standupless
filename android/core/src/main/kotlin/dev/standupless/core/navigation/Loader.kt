package dev.standupless.core.navigation

import dev.standupless.api.ApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * Loads one thing for the screens, and keeps the last answer while it loads again.
 *
 * @param T what is loaded.
 * @param scope ends the loads when it is cancelled.
 * @param fetch gets the value, and throws an [ApiException] when it cannot.
 */
public class Loader<T : Any>(
    private val scope: CoroutineScope,
    private val fetch: suspend () -> T,
) {
    private val results: MutableStateFlow<LoadState<T>> = MutableStateFlow(LoadState())
    private var running: Job? = null

    /** What is known so far. */
    public val state: StateFlow<LoadState<T>> = results.asStateFlow()

    /** Loads the value, or does nothing when a load is under way. */
    @Synchronized
    public fun load() {
        if (running?.isActive == true) return
        results.update { current -> current.copy(isLoading = true) }
        running =
            scope.launch {
                results.value =
                    try {
                        LoadState(value = fetch())
                    } catch (error: ApiException) {
                        LoadState(value = results.value.value, failure = error.toLoadFailure())
                    }
            }
    }
}
