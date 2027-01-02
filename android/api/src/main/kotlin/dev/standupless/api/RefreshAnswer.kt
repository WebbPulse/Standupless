package dev.standupless.api

/** What the server said about a session when asked to refresh it. */
public sealed interface RefreshAnswer {
    /**
     * The session goes on with new tokens.
     *
     * @property accessToken the new access token, which must never be logged or put in an error.
     * @property refreshToken the new refresh token, which replaces the one that was sent.
     */
    public class Renewed(public val accessToken: String, public val refreshToken: RefreshToken) :
        RefreshAnswer {
        /**
         * Describes the answer without revealing its tokens.
         *
         * @return the same text for every answer.
         */
        override fun toString(): String = "Renewed(redacted)"
    }

    /** The session is over. */
    public data object Ended : RefreshAnswer
}
