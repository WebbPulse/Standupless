package dev.standupless.api

/** Supplies cookies that an environment wants on every request besides the API's own. */
public fun interface ExtraCookies {
    /**
     * Finds the cookies for a request that is about to be sent.
     *
     * It is called on a background thread, and only for requests over TLS.
     *
     * @param host the server that the request goes to.
     * @return the cookies as the `Cookie` header carries them, or `null` for none. They must never
     * be logged or put in an error.
     */
    public fun headerFor(host: String): String?
}
