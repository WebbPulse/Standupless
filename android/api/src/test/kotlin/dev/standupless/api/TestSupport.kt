package dev.standupless.api

import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertThrows

/** The session that the tests' clients belong to. */
internal const val SESSION_ID: String = "session-1"

/**
 * Creates a token of the tests' own session.
 *
 * @param value the token.
 * @return the token with its session.
 */
internal fun ownToken(value: String): AccessToken = AccessToken(SESSION_ID, value)

/**
 * Runs a call that has to fail.
 *
 * @param T the expected error.
 * @param call the call.
 * @return the error, to look at it further.
 */
internal inline fun <reified T : Throwable> assertFails(noinline call: suspend () -> Unit): T =
    assertThrows(T::class.java) { runBlocking { call() } }

/**
 * A token source that a test controls.
 *
 * @param current the current token.
 * @param refreshed what a refresh answers.
 */
internal class StubTokens(
    @Volatile var current: AccessToken?,
    private val refreshed: suspend () -> AccessToken? = { error("Unexpected refresh") },
) : AccessTokenSource {
    private val refreshes: AtomicInteger = AtomicInteger()

    /** How many refreshes were started. */
    val refreshCount: Int
        get() = refreshes.get()

    /**
     * Reads the current token.
     *
     * @return the token.
     */
    override suspend fun accessToken(): AccessToken? = current

    /**
     * Refreshes as the test says, and keeps the new token.
     *
     * @return the new token.
     */
    override suspend fun refreshAccessToken(): AccessToken? {
        refreshes.incrementAndGet()
        return refreshed().also { token -> current = token }
    }
}
