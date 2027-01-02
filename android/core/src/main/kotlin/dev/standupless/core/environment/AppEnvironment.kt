package dev.standupless.core.environment

private val HOST_PATTERN: Regex = Regex("[a-z0-9-]+(\\.[a-z0-9-]+)+")
private val ORIGIN_PATTERN: Regex = Regex("https://$HOST_PATTERN")
private val SCHEME_PATTERN: Regex = Regex("[a-z][a-z0-9+.-]*")

/**
 * The one hosted environment a build talks to.
 *
 * @property name which environment this is.
 * @property appHost the bare host that serves the web app and its links.
 * @property urlScheme the custom scheme the sign-in return arrives on.
 * @property apiBaseUrl the HTTPS origin of the API, without a trailing slash.
 * @throws IllegalArgumentException when a value is malformed or the API is not on HTTPS.
 */
public data class AppEnvironment(
    public val name: EnvironmentName,
    public val appHost: String,
    public val urlScheme: String,
    public val apiBaseUrl: String,
) {
    init {
        require(HOST_PATTERN.matches(appHost)) { "Not a bare host: $appHost" }
        require(SCHEME_PATTERN.matches(urlScheme)) { "Not a URL scheme: $urlScheme" }
        require(ORIGIN_PATTERN.matches(apiBaseUrl)) { "Not an HTTPS origin: $apiBaseUrl" }
    }

    /** The bare host that serves the API. */
    public val apiHost: String
        get() = apiBaseUrl.removePrefix("https://")

    /** The address the browser returns to when sign-in finishes, without its query. */
    public val signInReturnUrl: String
        get() = "$urlScheme://auth/handoff"
}
