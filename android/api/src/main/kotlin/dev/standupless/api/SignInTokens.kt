package dev.standupless.api

/**
 * The tokens of a session that just started.
 *
 * @property accessToken the access token, which must never be logged or put in an error.
 * @property refreshToken the token that keeps the session going.
 */
public class SignInTokens(public val accessToken: String, public val refreshToken: RefreshToken) {
    /**
     * Describes the tokens without revealing them.
     *
     * @return the same text for all tokens.
     */
    override fun toString(): String = "SignInTokens(redacted)"
}
