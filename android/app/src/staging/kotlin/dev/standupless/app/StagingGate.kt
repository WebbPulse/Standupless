package dev.standupless.app

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

private val COOKIE_NAMES: Set<String> =
    setOf(
        "CloudFront-Hash-Algorithm",
        "CloudFront-Key-Pair-Id",
        "CloudFront-Policy",
        "CloudFront-Signature",
    )
private val COOKIE_VALUE: Regex = Regex("[A-Za-z0-9_~-]+")

/**
 * Gets the staging app through the gate in front of staging.
 *
 * It uses the cookies of a person's own sign-in to the gate. Production builds do not contain it.
 *
 * @param host the staging web app's host.
 * @param readCookies reads the gate page's cookies for an address. Expired ones are left out.
 */
internal class StagingGate(host: String, private val readCookies: (String) -> String?) {
    private val api: String = "api.$host"
    private val realtime: String = "realtime.$host"
    private val opened: MutableStateFlow<Boolean> = MutableStateFlow(false)

    /** The page where somebody signs in to the gate. */
    val page: String = "https://$host/_auth/login"

    /** Whether the gate was open when it was last looked at. */
    val isOpen: StateFlow<Boolean> = opened.asStateFlow()

    /**
     * Looks whether the gate is open.
     *
     * @return whether it is.
     */
    fun check(): Boolean {
        opened.value = readPass() != null
        return opened.value
    }

    /**
     * Finds the cookies for a request, and notices when they have expired.
     *
     * @param server the server that the request goes to.
     * @return the cookies, or `null` when the gate is closed or the server is neither staging's API
     * nor its realtime server.
     */
    fun headerFor(server: String): String? {
        if (server != api && server != realtime) return null
        return readPass().also { pass -> opened.value = pass != null }
    }

    /**
     * Picks the gate's cookies out of the page's.
     *
     * @return them as a header, or `null` unless all of them are there.
     */
    private fun readPass(): String? {
        val pass =
            readCookies("https://$api/")
                .orEmpty()
                .split(";")
                .map { cookie -> cookie.trim().split("=", limit = 2) }
                .filter { parts -> parts.size == 2 && parts[0] in COOKIE_NAMES }
                .filter { (_, value) -> COOKIE_VALUE.matches(value) }
                .associate { (name, value) -> name to value }
        if (pass.keys != COOKIE_NAMES) return null
        return pass.entries.joinToString("; ") { (name, value) -> "$name=$value" }
    }
}
