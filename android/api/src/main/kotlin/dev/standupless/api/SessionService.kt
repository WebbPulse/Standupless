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
     * Asks the server once to end a session.
     *
     * It returns normally even when the server cannot be reached or answers with an error, so the
     * session may then go on there until it runs out.
     *
     * @param token a refresh token of the session. One that is already used still ends it.
     */
    public suspend fun signOut(token: RefreshToken)
}
