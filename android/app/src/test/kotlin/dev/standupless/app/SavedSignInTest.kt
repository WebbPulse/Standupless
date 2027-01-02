package dev.standupless.app

import android.os.Bundle
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/** Tests for a sign-in during which Android stops the app behind the browser. */
@RunWith(RobolectricTestRunner::class)
@Config(application = TestApplication::class)
class SavedSignInTest {
    /** The activity's saved state carries the sign-in from one process to the next. */
    @Test
    fun carriesTheSignInOver() {
        val app = RuntimeEnvironment.getApplication() as TestApplication
        assertNull(app.signIn.save())
        val saved = "5000 ${"a".repeat(43)}"
        val before = Bundle()
        before.putString(SAVED_SIGN_IN, saved)
        val activity = Robolectric.buildActivity(MainActivity::class.java).create(before)
        assertEquals(saved, app.signIn.save())

        val after = Bundle()
        activity.saveInstanceState(after)
        assertEquals(saved, after.getString(SAVED_SIGN_IN))
    }
}
