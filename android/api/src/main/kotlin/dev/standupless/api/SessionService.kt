package dev.standupless.api

import kotlin.time.Duration

/** Keeps sessions going and ends them on the server. */
public interface SessionService {
    /**
     * Trades a refresh token for new tokens. The server accepts each one only once.
     *
     * @param token the session's refresh token.
     * @param timeout how long to wait for an answer.
     * @return the new tokens, or that the session is over.
     * @throws RefreshException when the answer does not say either.
     */
    public suspend fun refresh(token: RefreshToken, timeout: Duration): RefreshAnswer

    /**
     * Asks the server to end a session, and ignores a failure to reach it.
     *
     * @param token a refresh token of the session. One that is already used still ends it.
     */
    public suspend fun signOut(token: RefreshToken)
}
