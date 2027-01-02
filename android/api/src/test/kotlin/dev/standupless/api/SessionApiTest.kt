package dev.standupless.api

import dev.standupless.api.model.PushDeviceRemove
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.SocketEffect
import okhttp3.Headers.Companion.headersOf
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

private const val OLD_COOKIE: String = "wp_refresh_staging=old-secret"
private const val NEW_COOKIE: String = "wp_refresh_staging=new-secret"
private const val TOKENS: String = """{"access_token": "access-secret"}"""

/** Tests for the calls that refresh a session and end it. */
class SessionApiTest {
    private val server: MockWebServer = MockWebServer()
    private val api: SessionApi by lazy { SessionApi(ApiServer(server.url("/"))) }
    private val token: RefreshToken = checkNotNull(RefreshToken.parse(OLD_COOKIE))

    private val handoff: Handoff = Handoff("code-secret", "proof-secret", "app")

    /** Starts the server. */
    @Before
    fun startServer() {
        server.start()
    }

    /** Stops the server. */
    @After
    fun stopServer() {
        server.close()
    }

    /** A sign-in sends the code with its proof, and no other credential. */
    @Test
    fun redeemsACode() {
        server.enqueue(renewal())
        val tokens = redeem()
        assertEquals("access-secret", tokens.accessToken)
        assertEquals(NEW_COOKIE, tokens.refreshToken.cookie)

        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/auth/desktop-handoff/exchange", request.target)
        assertNull(request.headers["Cookie"])
        assertNull(request.headers["Authorization"])
        val body = checkNotNull(request.body).utf8()
        assertEquals(
            Json.parseToJsonElement(
                """{"code": "code-secret", "code_verifier": "proof-secret", "scheme": "app"}""",
            ),
            Json.parseToJsonElement(body),
        )
    }

    /** A code is sent only once, and no failure shows it. */
    @Test
    fun neverRepeatsACode() {
        val answers =
            listOf(
                MockResponse(code = 400, body = """{"error_code": "HANDOFF_INVALID"}"""),
                MockResponse(code = 307, headers = headersOf("Location", "/elsewhere")),
                MockResponse(code = 503, headers = headersOf("Retry-After", "0")),
                MockResponse(body = TOKENS),
                MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build(),
            )
        val failures =
            answers.mapIndexed { index, answer ->
                server.enqueue(answer)
                val failure = assertFails<HandoffException> { redeem() }
                assertFalse(failure.toString().contains("secret"))
                assertEquals(index + 1, server.requestCount)
                failure.javaClass
            }
        val expected =
            listOf(
                HandoffException.CodeRefused::class.java,
                HandoffException.Refused::class.java,
                HandoffException.Refused::class.java,
                HandoffException.UnusableAnswer::class.java,
                HandoffException.NoAnswer::class.java,
            )
        assertEquals(expected, failures)
    }

    /** The environment's cookies go next to the session's own. */
    @Test
    fun addsTheEnvironmentsCookies() {
        val cookies = ExtraCookies { host -> "gate=$host" }
        val gated = SessionApi(ApiServer(server.url("/"), cookies))
        repeat(2) { server.enqueue(renewal()) }
        runBlocking {
            gated.redeem(handoff)
            gated.refresh(token, 5.seconds)
        }
        val gate = "gate=${server.hostName}"
        assertEquals(gate, server.takeRequest().headers["Cookie"])
        assertEquals("$OLD_COOKIE; $gate", server.takeRequest().headers["Cookie"])
    }

    /** The server tells current apps from old pages by the version in the query. */
    @Test
    fun refreshesAtTheMarkedRoute() {
        server.enqueue(renewal())
        val answer = refresh() as RefreshAnswer.Renewed
        assertEquals("access-secret", answer.accessToken)
        assertEquals(NEW_COOKIE, answer.refreshToken.cookie)

        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/auth/refresh?v=2", request.target)
        assertEquals(OLD_COOKIE, request.headers["Cookie"])
        assertNull(request.headers["Authorization"])
        assertNull(request.headers["Origin"])
    }

    /** Only the server's own words end a session. */
    @Test
    fun knowsWhenASessionIsOver() {
        val codes = listOf("NO_SESSION", "ACCOUNT_DELETED", "ACCOUNT_DISABLED", "ACCOUNT_IS_AGENT")
        codes.forEach { code ->
            server.enqueue(MockResponse(code = 401, body = """{"error_code": "$code"}"""))
            assertSame(RefreshAnswer.Ended, refresh())
        }
    }

    /** Any other refusal leaves the session alone, and the token unused. */
    @Test
    fun keepsTheSessionOnOtherRefusals() {
        val answers =
            listOf(
                MockResponse(code = 401, body = """{"error_code": "CLIENT_OUTDATED"}"""),
                MockResponse(code = 401, body = "<html>Gateway</html>"),
                MockResponse(code = 403),
                MockResponse(code = 429),
            )
        answers.forEach { answer ->
            server.enqueue(answer)
            val failure = assertFails<RefreshException.Refused> { refresh() }
            assertEquals(answer.code, failure.status)
            assertFalse(failure.mayHaveUsedToken)
        }
    }

    /** A redirect is not followed, because the cookie would go along. */
    @Test
    fun followsNoRedirect() {
        server.enqueue(MockResponse(code = 307, headers = headersOf("Location", "/elsewhere")))
        assertFails<RefreshException.Refused> { refresh() }
        assertEquals(1, server.requestCount)
    }

    /** A lost or broken answer may have used the token, and is asked for only once here. */
    @Test
    fun reportsALostAnswer() {
        val answers =
            listOf(
                MockResponse(code = 503, headers = headersOf("Retry-After", "0")),
                MockResponse(body = TOKENS),
                MockResponse(headers = headersOf("Set-Cookie", NEW_COOKIE), body = "{}"),
                MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build(),
            )
        answers.forEachIndexed { index, answer ->
            server.enqueue(answer)
            val failure = assertFails<RefreshException> { refresh() }
            assertTrue(failure.mayHaveUsedToken)
            assertFalse(failure.toString().contains("secret"))
            assertEquals(index + 1, server.requestCount)
        }
    }

    /** A server that does not answer is given up on in time. */
    @Test
    fun stopsWaiting() {
        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.Stall).build())
        assertFails<RefreshException.NoAnswer> { api.refresh(token, 200.milliseconds) }
    }

    /** Signing out names the session, and says whether the server confirmed it. */
    @Test
    fun signsOut() {
        server.enqueue(MockResponse(code = 204))
        assertTrue(runBlocking { api.signOut(token) })
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/auth/logout", request.target)
        assertEquals(OLD_COOKIE, request.headers["Cookie"])

        val failures =
            listOf(
                MockResponse(code = 503, body = """{"error_code": "SIGN_OUT_INCOMPLETE"}"""),
                MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build(),
            )
        failures.forEach { answer ->
            server.enqueue(answer)
            assertFalse(runBlocking { api.signOut(token) })
        }
    }

    /** Only the refresh cookie is a token, and only with characters a header can carry. */
    @Test
    fun readsOnlyRefreshCookies() {
        assertNotNull(RefreshToken.parse("wp_refresh=abc.DEF-1_2~3"))
        val others = listOf("", "wp_refresh", "wp_refresh=", "session=a", "wp_refresh=a; b=c")
        others.forEach { text -> assertNull(RefreshToken.parse(text)) }
        assertNull(RefreshToken.parse("wp_refresh=a\n"))
    }

    /** Nothing that holds a token shows it when it is logged. */
    @Test
    fun neverShowsAToken() {
        server.enqueue(renewal())
        val device = PushDeviceRemove(token = "push-secret")
        server.enqueue(renewal())
        listOf(token, refresh(), device, handoff, redeem()).forEach { value ->
            assertFalse(value.toString().contains("secret"))
        }
    }

    /**
     * Redeems the code.
     *
     * @return the new session's tokens.
     */
    private fun redeem(): SignInTokens = runBlocking { api.redeem(handoff) }

    /**
     * Refreshes with the old token.
     *
     * @return what the server said.
     */
    private fun refresh(): RefreshAnswer = runBlocking { api.refresh(token, 5.seconds) }

    /**
     * Creates the answer to a successful refresh.
     *
     * @return the answer.
     */
    private fun renewal(): MockResponse = MockResponse(
        headers = headersOf("Set-Cookie", "$NEW_COOKIE; Path=/api/auth; HttpOnly; Secure"),
        body = TOKENS,
    )
}
