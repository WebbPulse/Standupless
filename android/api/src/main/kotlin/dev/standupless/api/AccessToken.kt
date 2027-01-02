package dev.standupless.api

/**
 * An access token and the session it belongs to.
 *
 * @property sessionId names the signed-in session, and stays the same when its token is refreshed.
 * @property value the token itself, which must never be logged or put in an error.
 */
public class AccessToken(public val sessionId: String, public val value: String) {
    /**
     * Describes the token without revealing it.
     *
     * @return the same text for every token.
     */
    override fun toString(): String = "AccessToken(redacted)"
}
