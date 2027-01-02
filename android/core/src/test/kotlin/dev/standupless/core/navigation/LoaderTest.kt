package dev.standupless.core.navigation

import dev.standupless.api.ApiException
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for what a screen sees while something loads. */
class LoaderTest {
    private val scope: CoroutineScope = CoroutineScope(Dispatchers.Default)

    /** Ends what a test left running. */
    @After
    fun stop() {
        scope.cancel()
    }

    /** A failed reload keeps the last value and says why, and a good one clears the failure. */
    @Test
    fun keepsTheLastValue() {
        val answers =
            ArrayDeque<() -> String>(listOf({ "a" }, { throw offline() }, { "b" }))
        val loader = Loader(scope) { answers.removeFirst()() }
        assertEquals(LoadState<String>(), loader.state.value)
        loader.load()
        assertEquals(LoadState("a"), loader.state.waitFor { !it.isLoading })
        loader.load()
        val failed = loader.state.waitFor { !it.isLoading }
        assertEquals(LoadState("a", LoadFailure.OFFLINE), failed)
        loader.load()
        assertEquals(LoadState("b"), loader.state.waitFor { !it.isLoading })
    }

    /** Asking twice at once loads once. */
    @Test
    fun joinsLoads() {
        val answer = CompletableDeferred<String>()
        val fetches = AtomicInteger()
        val loader =
            Loader(scope) {
                fetches.incrementAndGet()
                answer.await()
            }
        loader.load()
        loader.load()
        assertTrue(loader.state.value.isLoading)
        answer.complete("a")
        loader.state.waitFor { !it.isLoading }
        assertEquals(1, fetches.get())
    }

    /** Only a missing connection is called offline, also when it stopped a token refresh. */
    @Test
    fun tellsOfflineFromAFailingServer() {
        val failures =
            mapOf(
                offline() to LoadFailure.OFFLINE,
                ApiException.TokenUnavailable("NoAnswer", true) to LoadFailure.OFFLINE,
                ApiException.TokenUnavailable("Refused", false) to LoadFailure.SERVER,
                ApiException.Server(503, null) to LoadFailure.SERVER,
            )
        failures.forEach { (error, failure) -> assertEquals(failure, error.toLoadFailure()) }
    }
}
