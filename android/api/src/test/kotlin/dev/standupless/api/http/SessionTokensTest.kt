package dev.standupless.api.http

import dev.standupless.api.AccessToken
import dev.standupless.api.ApiException
import dev.standupless.api.RefreshException
import dev.standupless.api.SESSION_ID
import dev.standupless.api.StubTokens
import dev.standupless.api.assertFails
import dev.standupless.api.ownToken
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for the order in which refreshes and their callers can come and go. */
class SessionTokensTest {
    /** A request refused with an older token uses the newer one without another refresh. */
    @Test
    fun usesATokenThatAlreadyChanged() {
        val source = StubTokens(ownToken("new"))
        val token = runBlocking { SessionTokens(SESSION_ID, source).replacing(ownToken("old")) }
        assertEquals("new", token?.value)
        assertEquals(0, source.refreshCount)
    }

    /** Leaving a screen must not break the refresh that other requests wait for. */
    @Test
    fun keepsTheSharedRefreshWhenOneCallerIsCancelled() {
        val answer = CompletableDeferred<AccessToken?>()
        val source = StubTokens(ownToken("old")) { answer.await() }
        val tokens = SessionTokens(SESSION_ID, source)
        val token =
            runBlocking {
                val (first, second) =
                    List(2) {
                        async(start = CoroutineStart.UNDISPATCHED) {
                            tokens.replacing(ownToken("old"))
                        }
                    }
                first.cancelAndJoin()
                answer.complete(ownToken("new"))
                second.await()
            }
        assertEquals("new", token?.value)
        assertEquals(1, source.refreshCount)
    }

    /** A refresh that times out has failed, although coroutines call that a cancellation. */
    @Test
    fun reportsATimeoutInTheSourceAsAFailure() {
        val source = StubTokens(ownToken("old")) { withTimeout(1) { awaitCancellation() } }
        val tokens = SessionTokens(SESSION_ID, source)
        assertFails<ApiException.TokenUnavailable> { tokens.replacing(ownToken("old")) }
    }

    /** A refresh without an answer tells the app that it is offline, and other failures do not. */
    @Test
    fun tellsWhetherTheDeviceIsOffline() {
        val failures =
            mapOf(
                RefreshException.NoAnswer("Timeout") to true,
                RefreshException.ServerFailure(503) to false,
                RefreshException.Refused(403) to false,
            )
        failures.forEach { (error, isOffline) ->
            val tokens = SessionTokens(SESSION_ID, StubTokens(ownToken("old")) { throw error })
            val failure =
                assertFails<ApiException.TokenUnavailable> { tokens.replacing(ownToken("old")) }
            assertEquals(isOffline, failure.isOffline)
        }
    }

    /** A failed refresh is not remembered, so the next request can try again. */
    @Test
    fun refreshesAgainAfterAFailure() {
        val answers = ArrayDeque(listOf(null, ownToken("new")))
        val source =
            StubTokens(ownToken("old")) { answers.removeFirst() ?: error("No network") }
        val tokens = SessionTokens(SESSION_ID, source)
        assertFails<ApiException.TokenUnavailable> { tokens.replacing(ownToken("old")) }
        val token = runBlocking { tokens.replacing(ownToken("old")) }
        assertEquals("new", token?.value)
    }
}
