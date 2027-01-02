package dev.standupless.core.navigation

import dev.standupless.api.ApiException

/**
 * What a screen knows about something that it loads.
 *
 * With no value, no failure and nothing under way, it was not asked for yet.
 *
 * @param T what is loaded.
 * @property value what the last load that worked gave. A later failure keeps it.
 * @property failure why the last load did not work, or `null` when it did.
 * @property isLoading whether a load is under way.
 */
public data class LoadState<out T : Any>(
    val value: T? = null,
    val failure: LoadFailure? = null,
    val isLoading: Boolean = false,
)

/** Why a load did not work. */
public enum class LoadFailure {
    /** The server could not be reached. */
    OFFLINE,

    /** The server was reached and gave no usable answer. */
    SERVER,
}

/**
 * Tells what to say about a call that failed.
 *
 * @return the reason in the screens' terms.
 */
public fun ApiException.toLoadFailure(): LoadFailure {
    val isOffline =
        this is ApiException.Connection || (this is ApiException.TokenUnavailable && isOffline)
    return if (isOffline) LoadFailure.OFFLINE else LoadFailure.SERVER
}
