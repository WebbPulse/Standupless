package dev.standupless.app

import android.webkit.WebView
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.core.view.allViews
import androidx.test.ext.junit.rules.ActivityScenarioRule
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf

private const val WAIT: Long = 10_000

/** Tests for the page that stands in front of the staging app. */
@RunWith(RobolectricTestRunner::class)
class StagingGatePageTest {
    /** Launches [MainActivity] and reads its Compose tree. */
    @get:Rule
    val compose: AndroidComposeTestRule<ActivityScenarioRule<MainActivity>, MainActivity> =
        createAndroidComposeRule<MainActivity>()

    /** The app stays hidden until the page has left its cookies. */
    @Test
    fun hidesTheAppUntilTheGateIsOpen() {
        val signIn = compose.activity.getString(R.string.sign_in)
        compose.waitForIdle()
        compose.onNodeWithText(signIn).assertDoesNotExist()
        compose.runOnUiThread {
            val page = shadowOf(findPage())
            assertEquals("https://staging.standupless.dev/_auth/login", page.lastLoadedUrl)
            addGateCookies()
            page.webViewClient.onPageFinished(findPage(), "https://staging.standupless.dev/")
        }
        compose.waitUntil(WAIT) {
            compose.onAllNodes(hasText(signIn)).fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithText(signIn).assertIsDisplayed()
    }

    /**
     * Finds the gate's page on the screen.
     *
     * @return its view.
     */
    private fun findPage(): WebView =
        compose.activity.window.decorView.allViews.filterIsInstance<WebView>().single()
}
