package dev.standupless.app

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import androidx.annotation.StringRes
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.core.net.toUri
import androidx.test.ext.junit.rules.ActivityScenarioRule
import dev.standupless.core.signin.SignInState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowActivity.IntentForResult

private const val WAIT: Long = 10_000

/** Tests for signing in from the app's only activity. */
@RunWith(RobolectricTestRunner::class)
@Config(application = TestApplication::class)
class MainActivityTest {
    /** Launches [MainActivity] and reads its Compose tree. */
    @get:Rule
    val compose: AndroidComposeTestRule<ActivityScenarioRule<MainActivity>, MainActivity> =
        createAndroidComposeRule<MainActivity>()

    private val app: TestApplication
        get() = compose.activity.application as TestApplication

    private val returned: Intent =
        Intent(Intent.ACTION_VIEW, "${buildEnvironment.signInReturnUrl}?code=code-1".toUri())

    /** Somebody who is not signed in sees the app's name and the way in. */
    @Test
    fun offersToSignIn() {
        waitFor(R.string.sign_in)
        compose.onNodeWithText(text(R.string.app_name)).assertIsDisplayed()
        compose.onNodeWithText(text(R.string.sign_in)).assertIsDisplayed()
    }

    /** The page opens in an Auth Tab, or in a Custom Tab where there is none. */
    @Test
    fun opensThePageInAnAuthTab() {
        val intent = openPage().intent
        assertEquals(Intent.ACTION_VIEW, intent.action)
        val page = "https://${buildEnvironment.appHost}/desktop-handoff?code_challenge="
        assertTrue(intent.dataString.orEmpty().startsWith(page))
        assertTrue(intent.getBooleanExtra("androidx.browser.auth.extra.LAUNCH_AUTH_TAB", false))
        assertEquals(
            buildEnvironment.urlScheme,
            intent.getStringExtra("androidx.browser.auth.extra.REDIRECT_SCHEME"),
        )
        assertTrue(intent.hasExtra("android.support.customtabs.extra.SESSION"))
    }

    /** An Auth Tab gives its return as the activity's result. */
    @Test
    fun finishesFromAnAuthTab() {
        val page = openPage()
        compose.runOnUiThread {
            shadowOf(compose.activity).receiveResult(page.intent, Activity.RESULT_OK, returned)
        }
        waitFor(R.string.problem_expired)
        assertEquals("code-1", app.service.redeemed.single().code)
    }

    /** A Custom Tab reports that it closed, and its return arrives as a link. */
    @Test
    fun finishesFromACustomTab() {
        val page = openPage()
        close(page)
        compose.runOnUiThread {
            Instrumentation().callActivityOnNewIntent(compose.activity, returned)
        }
        waitFor(R.string.problem_expired)
        assertEquals("code-1", app.service.redeemed.single().code)
        assertFalse(compose.activity.intent.dataString.orEmpty().contains("code-1"))
    }

    /** Closing the page leads back to the sign-in screen without an error. */
    @Test
    fun staysQuietWhenThePageIsClosed() {
        close(openPage())
        compose.onNodeWithText(text(R.string.sign_in)).assertIsDisplayed()
        assertEquals(SignInState(), app.signIn.state.value)
    }

    /** Without a browser the person learns what is missing. */
    @Test
    fun saysThatABrowserIsMissing() {
        waitFor(R.string.sign_in)
        shadowOf(app).checkActivities(true)
        compose.onNodeWithText(text(R.string.sign_in)).performClick()
        waitFor(R.string.problem_no_browser)
        assertNull(app.signIn.save())
    }

    /**
     * Starts a sign-in.
     *
     * @return what the browser was asked.
     */
    private fun openPage(): IntentForResult {
        waitFor(R.string.sign_in)
        compose.onNodeWithText(text(R.string.sign_in)).performClick()
        compose.waitForIdle()
        assertNotNull(app.signIn.save())
        return shadowOf(compose.activity).nextStartedActivityForResult
    }

    /**
     * Closes the page as a person does.
     *
     * @param page what the browser was asked.
     */
    private fun close(page: IntentForResult) {
        compose.runOnUiThread {
            shadowOf(compose.activity).receiveResult(page.intent, Activity.RESULT_CANCELED, null)
        }
        compose.waitForIdle()
    }

    /**
     * Waits until a text is on the screen.
     *
     * @param id the text.
     */
    private fun waitFor(@StringRes id: Int) {
        compose.waitUntil(WAIT) {
            compose.onAllNodes(hasText(text(id))).fetchSemanticsNodes().isNotEmpty()
        }
    }

    /**
     * Reads one of the app's texts.
     *
     * @param id the text.
     * @return it, in the test's language.
     */
    private fun text(@StringRes id: Int): String = compose.activity.getString(id)
}
