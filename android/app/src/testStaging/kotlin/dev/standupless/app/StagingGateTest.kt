package dev.standupless.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val PASS: String =
    "CloudFront-Policy=p_1~; CloudFront-Signature=s-1; CloudFront-Key-Pair-Id=K1; " +
        "CloudFront-Hash-Algorithm=SHA256"

/** Tests for which requests get through the staging gate. */
class StagingGateTest {
    private var cookies: String? = "theme=dark; $PASS; wp_refresh_staging=secret"
    private val gate: StagingGate = StagingGate("staging.example.com") { cookies }

    /** The name that the production test looks for is the right one. */
    @Test
    fun isPartOfStagingBuilds() {
        assertEquals(StagingGate::class.java, Class.forName(STAGING_GATE_CLASS))
    }

    /** API and realtime requests carry the gate's cookies and none of the page's others. */
    @Test
    fun opensTheApiAndTheRealtimeServer() {
        assertEquals(PASS, gate.headerFor("api.staging.example.com"))
        assertEquals(PASS, gate.headerFor("realtime.staging.example.com"))
        assertTrue(gate.isOpen.value)
    }

    /** No other server gets the cookies. */
    @Test
    fun keepsTheCookiesFromOtherServers() {
        val others =
            listOf(
                "staging.example.com",
                "api.example.com",
                "api.staging.example.com.example.net",
                "other.api.staging.example.com",
            )
        others.forEach { host -> assertNull(gate.headerFor(host)) }
    }

    /** When the cookies expire, the next request notices and the gate's page returns. */
    @Test
    fun noticesThatTheCookiesExpired() {
        assertTrue(gate.check())
        cookies = null
        assertNull(gate.headerFor("api.staging.example.com"))
        assertFalse(gate.isOpen.value)
    }

    /** Some of the cookies, or damaged ones, do not open the gate. */
    @Test
    fun needsEveryCookie() {
        val broken = listOf("", PASS.substringBeforeLast(";"), PASS.replace("K1", "K 1"))
        broken.forEach { text ->
            cookies = text
            assertFalse(gate.check())
            assertNull(gate.headerFor("api.staging.example.com"))
        }
    }
}
