package dev.standupless.api

import kotlin.time.Duration

/** Starts sessions, keeps them going and ends them on the server. */
public interface SessionService {
    /**
     * Trades the code of a browser sign-in for the tokens of a new session.
     *
     * The server takes each code only once, so never call this again with the same one.
     *
     * @param handoff the code and what proves that this app asked for it.
     * @return the tokens.
     * @throws HandoffException when there is no session.
     */
    public suspend fun redeem(handoff: Handoff): SignInTokens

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
     * When that fails the session may go on there until it runs out, so ask again. Repeating it is
     * safe.
     *
     * @param token a refresh token of the session. One that is already used still ends it.
     * @return whether the server confirmed it.
     */
    public suspend fun signOut(token: RefreshToken): Boolean
}
