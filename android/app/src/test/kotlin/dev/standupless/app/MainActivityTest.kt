package dev.standupless.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.test.ext.junit.rules.ActivityScenarioRule
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Tests for what the app shows when it opens. */
@RunWith(RobolectricTestRunner::class)
class MainActivityTest {
    /** Launches [MainActivity] and reads its Compose tree. */
    @get:Rule
    val compose: AndroidComposeTestRule<ActivityScenarioRule<MainActivity>, MainActivity> =
        createAndroidComposeRule<MainActivity>()

    /** The root screen names the app and the environment the flavor targets. */
    @Test
    fun showsTheAppNameAndEnvironment() {
        compose.onNodeWithText(compose.activity.getString(R.string.app_name)).assertIsDisplayed()
        compose.onNodeWithText(BuildConfig.FLAVOR).assertIsDisplayed()
    }
}
