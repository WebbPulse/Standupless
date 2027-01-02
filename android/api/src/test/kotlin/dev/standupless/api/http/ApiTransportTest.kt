package dev.standupless.api.http

import dev.standupless.api.ApiException
import dev.standupless.api.ApiServer
import dev.standupless.api.ExtraCookies
import dev.standupless.api.SESSION_ID
import dev.standupless.api.StanduplessApi
import dev.standupless.api.StubTokens
import dev.standupless.api.assertFails
import dev.standupless.api.ownToken
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.Headers.Companion.headersOf
import okhttp3.Request
import okhttp3.WebSocketListener
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test

/** Tests for redirects, errors and what the client keeps between requests. */
class ApiTransportTest {
    private val server: MockWebServer = MockWebServer()
    private val otherServer: MockWebServer = MockWebServer()
    private val api: StanduplessApi by lazy {
        StanduplessApi(ApiServer(server.url("/")), SESSION_ID, StubTokens(ownToken("token")))
    }

    /** Starts the API and another server. */
    @Before
    fun startServers() {
        server.start()
        otherServer.start()
    }

    /** Stops both servers. */
    @After
    fun stopServers() {
        server.close()
        otherServer.close()
    }

    /** The API may move a route on its own origin. */
    @Test
    fun followsARedirectWithinTheApi() {
        server.enqueue(MockResponse(code = 302, headers = headersOf("Location", "/moved")))
        server.enqueue(MockResponse(body = NO_WORKSPACES))
        runBlocking { api.listWorkspaces() }
        server.takeRequest()
        val moved = server.takeRequest()
        assertEquals("/moved", moved.target)
        assertEquals("Bearer token", moved.headers["Authorization"])
    }

    /** A redirect to another server is refused before anything is sent there. */
    @Test
    fun refusesARedirectToAnotherServer() {
        val location = otherServer.url("/moved").toString()
        listOf(302, 307).forEach { status ->
            server.enqueue(MockResponse(code = status, headers = headersOf("Location", location)))
            val failure = assertFails<ApiException.RedirectRefused> { api.listWorkspaces() }
            assertEquals(status, failure.status)
        }
        assertEquals(0, otherServer.requestCount)
    }

    /** Cookies would mix in the web sign-in, and a cache would outlive the session. */
    @Test
    fun keepsNoCookiesAndNoCache() {
        val headers = headersOf("Set-Cookie", "session=1", "Cache-Control", "max-age=3600")
        repeat(2) {
            server.enqueue(MockResponse(headers = headers, body = NO_WORKSPACES))
            runBlocking { api.listWorkspaces() }
        }
        assertEquals(2, server.requestCount)
        server.takeRequest()
        assertNull(server.takeRequest().headers["Cookie"])
        assertNull(httpClient(ApiServer(server.url("/"))).cache)
    }

    /** Too many requests is its own error, with the wait the API asks for. */
    @Test
    fun reportsARateLimitWithItsWait() {
        server.enqueue(
            MockResponse(code = 429, headers = headersOf("Retry-After", "30"), body = ERROR),
        )
        val failure = assertFails<ApiException.RateLimited> { api.listWorkspaces() }
        assertEquals(30.seconds, failure.retryAfter)
        assertEquals("NOPE", failure.error?.errorCode)
    }

    /** A failing API is its own error, also when something else wrote the answer. */
    @Test
    fun reportsAServerError() {
        server.enqueue(MockResponse(code = 502, body = "<html>Bad gateway</html>"))
        val failure = assertFails<ApiException.Server> { api.listWorkspaces() }
        assertEquals(502, failure.status)
        assertNull(failure.error)
    }

    /** A refusal says which status and code, and leaves the API's text out of its message. */
    @Test
    fun reportsARejection() {
        server.enqueue(MockResponse(code = 404, body = ERROR))
        val failure = assertFails<ApiException.Rejected> { api.listWorkspaces() }
        assertEquals("HTTP 404 NOPE", failure.message)
        assertEquals("Private text", failure.error?.message)
    }

    /** An unreadable answer is an error of its own, and no part of the answer is in it. */
    @Test
    fun keepsAnUnreadableAnswerOutOfTheError() {
        listOf(
            """{"workspaces":"$MARKER"}""",
            """{"workspaces":[{"id":"$MARKER"}]}""",
            """{"workspaces":[{"id":"1","created_at":"$MARKER"}]}""",
            """{"workspaces":[],"$MARKER""",
            MARKER,
        ).forEach { body ->
            server.enqueue(MockResponse(body = body))
            val failure = assertFails<ApiException.UnreadableAnswer> { api.listWorkspaces() }
            assertFalse(body, MARKER in failure.stackTraceToString())
        }
    }

    /** An error answer that is not the API's JSON stays out of the error too. */
    @Test
    fun keepsAnUnreadableErrorAnswerOutOfTheError() {
        listOf(401, 404, 429, 500).forEach { status ->
            server.enqueue(MockResponse(code = status, body = """{"message":"$MARKER"""))
            val client =
                StanduplessApi(ApiServer(server.url("/")), SESSION_ID, StubTokens(null))
            val failure = assertFails<ApiException> { client.listWorkspaces() }
            assertFalse("HTTP $status", MARKER in failure.stackTraceToString())
        }
    }

    /** No connection is an error of its own. */
    @Test
    fun reportsALostConnection() {
        val client = api
        server.close()
        assertFails<ApiException.Connection> { client.listWorkspaces() }
    }

    /** The environment's cookies open web sockets too, and never go to another server. */
    @Test
    fun givesTheEnvironmentsCookiesOnlyToTheApi() {
        val client = httpClient(ApiServer(server.url("/"), ExtraCookies { "gate=open" }))
        listOf(server, otherServer).forEach { target ->
            target.enqueue(MockResponse(code = 404))
            val request = Request.Builder().url(target.url("/")).build()
            client.newWebSocket(request, object : WebSocketListener() {})
        }
        assertEquals("gate=open", server.takeRequest().headers["Cookie"])
        assertNull(otherServer.takeRequest().headers["Cookie"])
    }

    /** An id cannot lead a request to another route. */
    @Test
    fun refusesAnIdThatChangesThePath() {
        listOf("", ".", "..").forEach { id ->
            assertFails<IllegalArgumentException> { api.readWorkspace(id) }
        }
        assertEquals(0, server.requestCount)
    }

    /** A separator inside an id is encoded, so it stays one segment. */
    @Test
    fun encodesSeparatorsInAnId() {
        server.enqueue(MockResponse(code = 404))
        assertFails<ApiException.Rejected> { api.readWorkspace("../users/me?a=b") }
        assertEquals("/api/workspaces/..%2Fusers%2Fme%3Fa=b", server.takeRequest().target)
    }

    private companion object {
        /** An empty list of workspaces. */
        const val NO_WORKSPACES: String = """{"workspaces":[]}"""

        /** Text that stands for private contents. */
        const val MARKER: String = "private-marker"

        /** An error as the API writes it. */
        const val ERROR: String =
            """{"status":404,"message":"Private text","request_id":"r1","error_code":"NOPE"}"""
    }
}
