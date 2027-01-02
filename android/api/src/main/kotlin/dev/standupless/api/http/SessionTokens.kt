package dev.standupless.api.http

import dev.standupless.api.AccessToken
import dev.standupless.api.AccessTokenSource
import dev.standupless.api.ApiException
import dev.standupless.api.RefreshException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

/**
 * The access tokens of one session.
 *
 * Requests that were refused at the same time share one refresh, because the server revokes a
 * session whose refresh token is used twice. A token of any other session is never handed out, so a
 * request made for one account cannot be sent as another.
 *
 * @param sessionId the only session whose tokens may be used.
 * @param source where tokens come from.
 */
internal class SessionTokens(
    private val sessionId: String,
    private val source: AccessTokenSource,
) {
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val lock: Any = Any()
    private var refresh: Deferred<AccessToken?>? = null

    /**
     * Reads the current token.
     *
     * @return the token, or `null` when nobody is signed in.
     * @throws ApiException when the token cannot be read or belongs to another session.
     */
    suspend fun current(): AccessToken? = ownToken { source.accessToken() }

    /**
     * Finds a token to use in place of one the API refused.
     *
     * A request that was refused after another one already refreshed gets that newer token.
     * Cancelling the caller does not cancel a refresh that others may be waiting for.
     *
     * @param refused the token the API refused.
     * @return another token, or `null` when the session is over.
     * @throws ApiException when the refresh failed or led to another session.
     */
    suspend fun replacing(refused: AccessToken): AccessToken? {
        while (true) {
            val (shared, isJoined) = join(refused)
            val token = ownToken { shared.await() }
            if (!isJoined || token?.value != refused.value) return token
        }
    }

    /**
     * Joins the refresh under way, or starts one.
     *
     * @param refused the token the API refused.
     * @return the refresh, and whether another request had already started it.
     */
    private fun join(refused: AccessToken): Pair<Deferred<AccessToken?>, Boolean> =
        synchronized(lock) {
            val running = refresh?.takeIf { it.isActive }
            val shared = running ?: scope.async { newerToken(refused) }
            refresh = shared
            shared to (running != null)
        }

    /**
     * Gets a token that is newer than the refused one, and refreshes only when there is none yet.
     *
     * @param refused the token the API refused.
     * @return the token, or `null` when the session is over.
     */
    private suspend fun newerToken(refused: AccessToken): AccessToken? {
        val current = source.accessToken()
        val isNewer = current != null && current.value != refused.value
        return if (isNewer) current else source.refreshAccessToken()
    }

    /**
     * Gets a token and checks whose it is.
     *
     * A source that is cancelled or times out while the caller is still waiting has failed, which
     * is not the same as the caller being cancelled.
     *
     * @param read gets the token.
     * @return the token, or `null` when there is none.
     * @throws ApiException when getting it failed or it belongs to another session.
     */
    private suspend fun ownToken(read: suspend () -> AccessToken?): AccessToken? {
        val token =
            try {
                read()
            } catch (error: Exception) {
                currentCoroutineContext().ensureActive()
                val isOffline = error is RefreshException.NoAnswer
                throw ApiException.TokenUnavailable(error.javaClass.name, isOffline)
            }
        if (token != null && token.sessionId != sessionId) throw ApiException.SessionReplaced()
        return token
    }
}
