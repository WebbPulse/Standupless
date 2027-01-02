package dev.standupless.api

/**
 * Where the client gets access tokens.
 *
 * Errors thrown here reach the caller as the cause of [ApiException.TokenUnavailable], so they must
 * not contain a token.
 */
public interface AccessTokenSource {
    /**
     * Reads the current access token.
     *
     * @return the token, or `null` when nobody is signed in.
     */
    public suspend fun accessToken(): AccessToken?

    /**
     * Gets a new access token after the API refused the current one.
     *
     * The client never calls this twice at the same time.
     *
     * @return the new token, or `null` only when the server has said that the session is over. Any
     * other failure, such as having no network, must be thrown, so that it is not taken for a
     * sign-out.
     */
    public suspend fun refreshAccessToken(): AccessToken?
}
