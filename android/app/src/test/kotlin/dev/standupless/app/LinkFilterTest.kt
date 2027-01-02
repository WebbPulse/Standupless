package dev.standupless.app

import android.app.Application
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.ApplicationInfo
import androidx.core.net.toUri
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf

/** Tests for the links the installed app claims from the browser. */
@RunWith(RobolectricTestRunner::class)
class LinkFilterTest {
    private val application: Application = RuntimeEnvironment.getApplication()

    /** The sign-in return opens the app. */
    @Test
    fun opensTheSignInReturn() {
        assertTrue(opensApp("${buildEnvironment.signInReturnUrl}?code=abc"))
    }

    /** Nothing else on the custom scheme opens the app. */
    @Test
    fun ignoresOtherAddressesOnTheScheme() {
        assertFalse(opensApp("${buildEnvironment.urlScheme}://auth/other"))
        assertFalse(opensApp("${buildEnvironment.urlScheme}://other/handoff"))
    }

    /** Issue links on the environment's own host open the app. */
    @Test
    fun opensIssueLinksOnItsOwnHost() {
        assertTrue(opensApp("https://${buildEnvironment.appHost}/w/acme/issues/ABC-1"))
    }

    /** Other pages and other hosts stay in the browser. */
    @Test
    fun leavesOtherWebLinksToTheBrowser() {
        assertFalse(opensApp("https://${buildEnvironment.appHost}/pricing"))
        assertFalse(opensApp("https://example.com/w/acme/issues/ABC-1"))
    }

    /** Session data must never leave the device in a backup. */
    @Test
    fun refusesBackup() {
        assertEquals(0, application.applicationInfo.flags and ApplicationInfo.FLAG_ALLOW_BACKUP)
    }

    /**
     * Asks Android whether a tapped link would reach this app.
     *
     * @param url the link to open.
     * @return true when an activity of this app handles it.
     */
    private fun opensApp(url: String): Boolean {
        shadowOf(application).checkActivities(true)
        val intent =
            Intent(Intent.ACTION_VIEW, url.toUri())
                .addCategory(Intent.CATEGORY_BROWSABLE)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .setPackage(application.packageName)
        return try {
            application.startActivity(intent)
            true
        } catch (_: ActivityNotFoundException) {
            false
        }
    }
}
