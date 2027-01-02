package dev.standupless.api

import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Before
import org.junit.Test

/** Tests for how requests are signed and how an expired token is replaced. */
class SessionTest {
    private val server: MockWebServer = MockWebServer()

    /** Starts an API that accepts only the token `new`. */
    @Before
    fun startServer() {
        server.dispatcher =
            object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val isAccepted = request.headers["Authorization"] == "Bearer new"
                    return if (isAccepted) {
                        MockResponse(body = """{"workspaces":[]}""")
                    } else {
                        MockResponse(code = 401)
                    }
                }
            }
        server.start()
    }

    /** Stops the API. */
    @After
    fun stopServer() {
        server.close()
    }

    /**
     * Creates a client of the tests' own session.
     *
     * @param tokens where its tokens come from.
     * @return the client.
     */
    private fun api(tokens: AccessTokenSource): StanduplessApi =
        StanduplessApi(ApiServer(server.url("/")), SESSION_ID, tokens)

    /**
     * Lists the tokens the API received, in order.
     *
     * @return each request's authorization header.
     */
    private fun authorizations(): List<String?> =
        List(server.requestCount) { server.takeRequest().headers["Authorization"] }

    /** A request carries the current token. */
    @Test
    fun sendsTheToken() {
        runBlocking { api(StubTokens(ownToken("new"))).listWorkspaces() }
        assertEquals(listOf("Bearer new"), authorizations())
    }

    /** Without a session there is nothing to send or refresh. */
    @Test
    fun sendsNoTokenWhenSignedOut() {
        val tokens = StubTokens(null)
        assertFails<ApiException.Unauthorized> { api(tokens).listWorkspaces() }
        assertEquals(listOf(null), authorizations())
        assertEquals(0, tokens.refreshCount)
    }

    /** An expired token is refreshed without the caller noticing. */
    @Test
    fun refreshesAndRetriesAfterA401() {
        val tokens = StubTokens(ownToken("old")) { ownToken("new") }
        runBlocking { api(tokens).listWorkspaces() }
        assertEquals(listOf("Bearer old", "Bearer new"), authorizations())
        assertEquals(1, tokens.refreshCount)
    }

    /** A new token that is refused too ends the call instead of looping. */
    @Test
    fun neverRetriesTwice() {
        val tokens = StubTokens(ownToken("old")) { ownToken("also old") }
        assertFails<ApiException.Unauthorized> { api(tokens).listWorkspaces() }
        assertEquals(listOf("Bearer old", "Bearer also old"), authorizations())
        assertEquals(1, tokens.refreshCount)
    }

    /** When the server has ended the session, the caller gets the 401. */
    @Test
    fun answersThe401WhenTheSessionIsOver() {
        val tokens = StubTokens(ownToken("old")) { null }
        assertFails<ApiException.Unauthorized> { api(tokens).listWorkspaces() }
        assertEquals(1, server.requestCount)
    }

    /** A failed refresh is its own error, so nobody is signed out for having no network. */
    @Test
    fun reportsAFailedRefreshAsUnavailable() {
        val tokens = StubTokens(ownToken("old")) { error("Bearer private") }
        val failure =
            assertFails<ApiException.TokenUnavailable> { api(tokens).listWorkspaces() }
        assertFalse("Bearer private" in failure.stackTraceToString())
        assertEquals(1, server.requestCount)
    }

    /** The server revokes a session that refreshes twice at once, so refreshes are shared. */
    @Test
    fun sharesOneRefreshBetweenConcurrent401s() {
        val tokens =
            StubTokens(ownToken("old")) {
                while (server.requestCount < CALLERS) delay(5)
                ownToken("new")
            }
        val api = api(tokens)
        runBlocking { List(CALLERS) { async { api.listWorkspaces() } }.awaitAll() }
        assertEquals(CALLERS * 2, server.requestCount)
        assertEquals(1, tokens.refreshCount)
    }

    /** A request for one account is never sent again as another account. */
    @Test
    fun neverRetriesWithAnotherAccountsToken() {
        val other = AccessToken("session-2", "new")
        val tokens = StubTokens(ownToken("old")) { other }
        assertFails<ApiException.SessionReplaced> { api(tokens).listWorkspaces() }
        assertEquals(listOf("Bearer old"), authorizations())
    }

    /** A client left over from one account sends nothing once another has signed in. */
    @Test
    fun sendsNothingForAnotherAccount() {
        val tokens = StubTokens(AccessToken("session-2", "new"))
        assertFails<ApiException.SessionReplaced> { api(tokens).listWorkspaces() }
        assertEquals(0, server.requestCount)
    }

    private companion object {
        /** How many requests are refused together. */
        const val CALLERS: Int = 8
    }
}
