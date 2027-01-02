package dev.standupless.api

import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for which addresses count as the API. */
class ApiServerTest {
    private val server: ApiServer = ApiServer.fromOrigin("https://api.standupless.dev")

    /** Any path on the API's own origin is the API. */
    @Test
    fun acceptsItsOwnOrigin() {
        assertTrue(server.hasSameOrigin("https://api.standupless.dev/api/users/me".toHttpUrl()))
        assertTrue(server.hasSameOrigin("https://API.standupless.dev:443/".toHttpUrl()))
    }

    /** Other hosts, look-alikes, ports and plain HTTP are not the API. */
    @Test
    fun refusesEveryOtherOrigin() {
        listOf(
            "https://api.staging.standupless.dev/",
            "https://api.standupless.dev.example.com/",
            "https://standupless.dev/",
            "https://api.standupless.dev:8443/",
            "http://api.standupless.dev/",
            "http://api.standupless.dev:443/",
        ).forEach { url -> assertFalse(url, server.hasSameOrigin(url.toHttpUrl())) }
    }

    /** A server is a bare HTTPS origin, so nothing else can slip into every address. */
    @Test
    fun rejectsAnythingButAnHttpsOrigin() {
        listOf(
            "",
            "api.standupless.dev",
            "http://api.standupless.dev",
            "https://api.standupless.dev/",
            "https://api.standupless.dev/v1",
            "https://api.standupless.dev?a=b",
            "https://user:secret@api.standupless.dev",
        ).forEach { origin ->
            assertThrows(IllegalArgumentException::class.java) { ApiServer.fromOrigin(origin) }
        }
    }

    /** A token printed by accident shows nothing. */
    @Test
    fun hidesTheTokenWhenPrinted() {
        assertEquals("AccessToken(redacted)", ownToken("secret").toString())
    }
}
