package dev.standupless.core.session

import dev.standupless.api.AccessToken
import dev.standupless.api.AccessTokenSource
import dev.standupless.api.RefreshAnswer
import dev.standupless.api.RefreshException
import dev.standupless.api.RefreshToken
import dev.standupless.api.SessionService
import kotlin.time.Duration
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull

/**
 * How long the first try of a refresh waits. The server repeats its answer to a used token for ten
 * seconds, so the second try has to start well within that.
 */
private val FIRST_TRY_TIMEOUT: Duration = 5.seconds

/** How long the second try waits, which is as long as the server may take. */
private val SECOND_TRY_TIMEOUT: Duration = 30.seconds

/**
 * The longest that a refresh keeps the app running. Both tries fit in it, with time left to save.
 */
private val HOLD_LIMIT: Duration = 40.seconds

/** The longest that signing out waits for the server. */
private val SIGN_OUT_LIMIT: Duration = 1500.milliseconds

/** How long to wait before each new try to end the session on the server. */
private val SIGN_OUT_PAUSES: List<Duration> = listOf(1.seconds, 5.seconds, 15.seconds)

/**
 * Holds the tokens of one signed-in session, from sign-in until it is over.
 *
 * It belongs to one sign-in for good. Once that is over it answers `null` for ever, so a request
 * that is still under way can never pick up the next account's token. Make only one store for a
 * session: it is what keeps refreshes from overlapping, however many clients share it.
 *
 * @param session the session, which is already in the vault.
 * @param accessToken the access token that came with the sign-in, if it just happened. It is only
 * ever in memory.
 * @param service refreshes and ends the session on the server.
 * @param vault where the session is kept between launches.
 * @param guard keeps the app running while a refresh is under way.
 * @param holdLimit the longest that one refresh keeps it running.
 * @param onEnd called once when the session is over.
 */
internal class SessionStore(
    private var session: StoredSession,
    private var accessToken: String?,
    private val service: SessionService,
    private val vault: SessionVault,
    private val guard: RefreshGuard,
    private val holdLimit: Duration = HOLD_LIMIT,
    private val onEnd: () -> Unit,
) : AccessTokenSource {
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val state: Mutex = Mutex()
    private var needsSaving: Boolean = false
    private var isOver: Boolean = false
    private var refresh: Deferred<String?>? = null

    /**
     * Reads the access token, and gets the first one after a launch.
     *
     * @return the token, or `null` when the session is over.
     * @throws RefreshException when there is no token yet and the server could not say.
     * @throws SessionStorageException when a new token could not be saved.
     */
    override suspend fun accessToken(): AccessToken? {
        state.withLock {
            val token = accessToken
            if (isOver) return null
            if (token != null && !needsSaving) return AccessToken(session.id, token)
        }
        return refreshAccessToken()
    }

    /**
     * Gets a new access token, or joins the refresh that is already under way.
     *
     * Cancelling the caller does not cancel the refresh, whose answer must not be lost. The new
     * refresh token is saved before this returns.
     *
     * @return the new token, or `null` when the session is over.
     * @throws RefreshException when the server could not say. The session then goes on.
     * @throws SessionStorageException when the new token could not be saved. The next call tries
     * again.
     */
    override suspend fun refreshAccessToken(): AccessToken? {
        val running =
            state.withLock {
                if (isOver) return null
                val running = refresh?.takeIf { it.isActive } ?: scope.async { renewWhileHeld() }
                refresh = running
                running
            }
        val token = running.await()
        return state.withLock {
            if (isOver || token == null) null else AccessToken(session.id, token)
        }
    }

    /**
     * Signs out. The session is over for the app at once, whatever the network does.
     *
     * Telling the server goes on after the longest wait. It is tried a few times, as long as the
     * app is running, and its failures are not reported.
     *
     * @throws SessionStorageException when the session may still be stored. All else is done by
     * then, and calling this again tries to remove it again.
     */
    suspend fun signOut() {
        val goodbye =
            scope.async {
                val (wasRunning, failure) = forget()
                if (wasRunning) {
                    val farewell = scope.launch { endOnServer() }
                    withTimeoutOrNull(SIGN_OUT_LIMIT) { farewell.join() }
                }
                failure
            }
        goodbye.await()?.let { failure -> throw failure }
    }

    /**
     * Renews the tokens, and keeps the app running until the new one is saved.
     *
     * If Android froze the app in between, the server would take the next refresh for a stolen
     * token and end the session.
     *
     * @return the new access token, or `null` when the server ended the session.
     */
    private suspend fun renewWhileHeld(): String? {
        val hold = guard.hold()
        val limit =
            scope.launch {
                delay(holdLimit)
                hold.close()
            }
        return try {
            renew()
        } finally {
            limit.cancel()
            hold.close()
        }
    }

    /**
     * Saves a new token that could not be saved before, or asks the server for one.
     *
     * @return the new access token, or `null` when the server ended the session.
     */
    private suspend fun renew(): String? {
        val current =
            state.withLock {
                if (needsSaving) {
                    save()
                    return accessToken
                }
                session.refreshToken
            }
        return when (val answer = askTwice(current)) {
            is RefreshAnswer.Renewed -> adopt(answer)

            RefreshAnswer.Ended -> {
                forget()
                null
            }
        }
    }

    /**
     * Asks the server for new tokens, and asks again at once if the answer was lost.
     *
     * The same token is sent again on purpose. If the server had used it, it repeats its answer
     * for ten seconds. If it had not, the token is still good. Later than that, sending it is
     * still the only way to find out, and it can only end a session that was already lost.
     *
     * @param token the refresh token.
     * @return what the server said.
     * @throws RefreshException when the second answer was lost too, or the request was refused.
     */
    private suspend fun askTwice(token: RefreshToken): RefreshAnswer = try {
        service.refresh(token, FIRST_TRY_TIMEOUT)
    } catch (error: RefreshException) {
        if (!error.mayHaveUsedToken) throw error
        service.refresh(token, SECOND_TRY_TIMEOUT)
    }

    /**
     * Takes over new tokens, and saves them unless the session is over.
     *
     * @param answer the new tokens.
     * @return the new access token.
     * @throws SessionStorageException when they could not be saved.
     */
    private suspend fun adopt(answer: RefreshAnswer.Renewed): String = state.withLock {
        session = StoredSession(session.id, answer.refreshToken)
        accessToken = answer.accessToken
        needsSaving = true
        save()
        answer.accessToken
    }

    /** Saves the newest refresh token. Only call it while holding [state]. */
    private fun save() {
        if (isOver) return
        vault.update(session)
        needsSaving = false
    }

    /**
     * Ends the session for the app and removes it from the vault.
     *
     * @return whether it was still running, and why it may still be stored, if it may.
     */
    private suspend fun forget(): Pair<Boolean, SessionStorageException?> {
        val result =
            state.withLock {
                val wasRunning = !isOver
                isOver = true
                val failure =
                    try {
                        vault.remove(session.id)
                        null
                    } catch (error: SessionStorageException) {
                        error
                    }
                wasRunning to failure
            }
        if (result.first) onEnd()
        return result
    }

    /** Ends the session on the server, including a token that a refresh is fetching meanwhile. */
    private suspend fun endOnServer() {
        val (token, running) = state.withLock { session.refreshToken to refresh }
        endOnServer(token)
        running?.join()
        val newest = state.withLock { session.refreshToken }
        if (newest !== token) endOnServer(newest)
    }

    /**
     * Ends the session on the server, and tries again when the server does not confirm it.
     *
     * @param token a refresh token of the session.
     */
    private suspend fun endOnServer(token: RefreshToken) {
        if (service.signOut(token)) return
        SIGN_OUT_PAUSES.forEach { pause ->
            delay(pause)
            if (service.signOut(token)) return
        }
    }
}
