package dev.standupless.app

import android.content.Context
import dev.standupless.core.environment.AppEnvironment
import dev.standupless.core.environment.EnvironmentName
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** Tests that the production flavor carries the production app's identity. */
@RunWith(RobolectricTestRunner::class)
class ProductionEnvironmentTest {
    /** The build talks only to the production service. */
    @Test
    fun targetsProduction() {
        assertEquals(
            AppEnvironment(
                name = EnvironmentName.PRODUCTION,
                appHost = "standupless.dev",
                urlScheme = "standupless",
                apiBaseUrl = "https://api.standupless.dev",
            ),
            buildEnvironment,
        )
    }

    /** The package name and label match the store listing. */
    @Test
    fun installsUnderItsOwnPackageAndLabel() {
        val context: Context = RuntimeEnvironment.getApplication()
        assertEquals("dev.standupless.app", context.packageName)
        assertEquals("Standupless", context.getString(R.string.app_name))
    }

    /** The staging gate's code is not in production builds, and nor are its cookies. */
    @Test
    fun containsNoStagingGate() {
        assertThrows(ClassNotFoundException::class.java) { Class.forName(STAGING_GATE_CLASS) }
        addGateCookies()
        assertNull(accessCookies.headerFor(buildEnvironment.apiHost))
    }
}
