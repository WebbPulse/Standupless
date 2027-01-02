package dev.standupless.api

import okhttp3.Cookie

private val COOKIE_NAME: Regex = Regex("wp_refresh(_[a-z0-9_]+)?")
private val COOKIE_VALUE: Regex = Regex("[A-Za-z0-9._~-]+")

/**
 * The token that keeps a session going, as the cookie the server sets and expects back.
 *
 * The server only ever sends it in a cookie, and names the cookie after its environment, so the
 * name is kept with the value.
 *
 * @property cookie the cookie as the `Cookie` header carries it, which is also the form to store.
 * It must never be logged or put in an error.
 */
public class RefreshToken private constructor(public val cookie: String) {
    /**
     * Describes the token without revealing it.
     *
     * @return the same text for every token.
     */
    override fun toString(): String = "RefreshToken(redacted)"

    /** Reads tokens. */
    public companion object {
        /**
         * Reads back a stored token.
         *
         * @param cookie the value of [RefreshToken.cookie] when it was stored.
         * @return the token, or `null` when the text is not a refresh cookie.
         */
        public fun parse(cookie: String): RefreshToken? =
            create(cookie.substringBefore("="), cookie.substringAfter("=", ""))

        /**
         * Finds the token among the cookies of an answer.
         *
         * @param cookies the cookies that the answer sets.
         * @return the last refresh token, or `null` when there is none.
         */
        internal fun find(cookies: List<Cookie>): RefreshToken? =
            cookies.mapNotNull { cookie -> create(cookie.name, cookie.value) }.lastOrNull()

        /**
         * Accepts only the refresh cookie, with a value that is safe to put in a header.
         *
         * @param name the cookie's name.
         * @param value the cookie's value.
         * @return the token, or `null` for any other cookie.
         */
        private fun create(name: String, value: String): RefreshToken? =
            if (COOKIE_NAME.matches(name) && COOKIE_VALUE.matches(value)) {
                RefreshToken("$name=$value")
            } else {
                null
            }
    }
}
