package dev.standupless.core.environment

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Tests for the values an [AppEnvironment] accepts and derives. */
class AppEnvironmentTest {
    private val staging: AppEnvironment =
        AppEnvironment(
            name = EnvironmentName.STAGING,
            appHost = "staging.standupless.dev",
            urlScheme = "standupless-staging",
            apiBaseUrl = "https://api.staging.standupless.dev",
        )

    /** The sign-in return uses the environment's own scheme. */
    @Test
    fun buildsTheSignInReturnUrlFromTheScheme() {
        assertEquals("standupless-staging://auth/handoff", staging.signInReturnUrl)
    }

    /** The API's host is its address without the scheme. */
    @Test
    fun readsTheApiHostFromItsAddress() {
        assertEquals("api.staging.standupless.dev", staging.apiHost)
    }

    /** A host has to be bare, so links cannot be built on a full URL. */
    @Test
    fun rejectsAHostThatIsNotBare() {
        listOf("", "https://standupless.dev", "standupless.dev/", "localhost").forEach { host ->
            assertThrows(IllegalArgumentException::class.java) { staging.copy(appHost = host) }
        }
    }

    /** A scheme follows the lowercase URL grammar that Android matches on. */
    @Test
    fun rejectsAMalformedScheme() {
        listOf("", "Standupless", "standupless://", "1standupless").forEach { scheme ->
            assertThrows(IllegalArgumentException::class.java) { staging.copy(urlScheme = scheme) }
        }
    }

    /** The API base URL is an HTTPS origin with no path. */
    @Test
    fun rejectsAnApiBaseUrlThatIsNotAnHttpsOrigin() {
        listOf(
            "",
            "api.standupless.dev",
            "http://api.standupless.dev",
            "https://api.standupless.dev/",
            "https://api.standupless.dev/v1",
        ).forEach { url ->
            assertThrows(IllegalArgumentException::class.java) { staging.copy(apiBaseUrl = url) }
        }
    }
}
