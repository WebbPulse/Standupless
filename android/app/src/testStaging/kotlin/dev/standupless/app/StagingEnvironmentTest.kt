package dev.standupless.app

import android.content.Context
import dev.standupless.core.environment.AppEnvironment
import dev.standupless.core.environment.EnvironmentName
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** Tests that the staging flavor carries the staging app's identity. */
@RunWith(RobolectricTestRunner::class)
class StagingEnvironmentTest {
    /** The build talks only to the staging service. */
    @Test
    fun targetsStaging() {
        assertEquals(
            AppEnvironment(
                name = EnvironmentName.STAGING,
                appHost = "staging.standupless.dev",
                urlScheme = "standupless-staging",
                apiBaseUrl = "https://api.staging.standupless.dev",
            ),
            buildEnvironment,
        )
    }

    /** The package name and label match the store listing. */
    @Test
    fun installsUnderItsOwnPackageAndLabel() {
        val context: Context = RuntimeEnvironment.getApplication()
        assertEquals("dev.standupless.app.staging", context.packageName)
        assertEquals("Standupless Staging", context.getString(R.string.app_name))
    }
}
