package dev.standupless.api

import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl

/**
 * The one API server a client talks to, and the only one that receives its access token.
 *
 * @property url the server's origin.
 * @property cookies the cookies that the environment wants on every request.
 */
public class ApiServer internal constructor(
    internal val url: HttpUrl,
    internal val cookies: ExtraCookies = ExtraCookies { null },
) {
    /**
     * Checks whether a URL leads to this server.
     *
     * @param other the URL to check.
     * @return true when the scheme, host and port are all the same.
     */
    internal fun hasSameOrigin(other: HttpUrl): Boolean =
        other.scheme == url.scheme && other.host == url.host && other.port == url.port

    /** Creates servers from their addresses. */
    public companion object {
        /**
         * Creates a server from its HTTPS address.
         *
         * @param origin the scheme and host, such as `https://api.standupless.dev`.
         * @param cookies the cookies that the environment wants on every request, if any.
         * @return the server.
         * @throws IllegalArgumentException when the address has anything else in it, or is not
         * HTTPS.
         */
        public fun fromOrigin(
            origin: String,
            cookies: ExtraCookies = ExtraCookies { null },
        ): ApiServer {
            val url = origin.toHttpUrl()
            require(origin == "https://${url.host}") { "Not an HTTPS origin" }
            return ApiServer(url, cookies)
        }
    }
}
