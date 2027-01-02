package dev.standupless.app

import androidx.activity.compose.setContent
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.rules.ActivityScenarioRule
import dev.standupless.core.signin.SignInState
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Tests for the screen of somebody who is not signed in. */
@RunWith(RobolectricTestRunner::class)
@Config(application = TestApplication::class)
class SignInScreenTest {
    /** Hosts the screen, and reads its Compose tree. */
    @get:Rule
    val compose: AndroidComposeTestRule<ActivityScenarioRule<MainActivity>, MainActivity> =
        createAndroidComposeRule<MainActivity>()

    /** After a sign-out that did not finish, trying again never signs the person in. */
    @Test
    fun finishesASignOut() {
        val calls = mutableListOf<String>()
        compose.runOnUiThread {
            compose.activity.setContent {
                SignInScreen(
                    state = SignInState(isSignOutUnfinished = true),
                    onSignIn = { calls += "sign in" },
                    onTryAgain = { calls += "restore" },
                    onSignOut = { calls += "sign out" },
                )
            }
        }
        val activity = compose.activity
        compose.onNodeWithText(activity.getString(R.string.problem_sign_out)).assertIsDisplayed()
        compose.onNodeWithText(activity.getString(R.string.try_again)).performClick()
        compose.onNodeWithText(activity.getString(R.string.sign_in)).performClick()
        assertEquals(listOf("sign out", "sign in"), calls)
    }
}
