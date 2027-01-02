package dev.standupless.app

import android.app.Application
import android.content.ComponentName
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import dev.standupless.core.session.ServiceRefreshGuard
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf

/** Tests for how the app asks Android to keep it running during a refresh. */
@RunWith(RobolectricTestRunner::class)
class ServiceRefreshGuardTest {
    private val application: Application = RuntimeEnvironment.getApplication()

    /** The service runs until the last refresh is done, however often each one lets go. */
    @Test
    fun runsUntilTheLastRefreshIsDone() {
        val guard = ServiceRefreshGuard(application)
        val first = guard.hold()
        val second = guard.hold()
        val started = shadowOf(application).nextStartedService.component
        first.close()
        first.close()
        assertNull(shadowOf(application).nextStoppedService)
        second.close()
        assertEquals(started, shadowOf(application).nextStoppedService.component)
    }

    /** The service is part of the app, and no other app can start it. */
    @Test
    fun keepsTheServiceToItself() {
        ServiceRefreshGuard(application).hold().close()
        val service = checkNotNull(shadowOf(application).nextStartedService.component)
        assertFalse(application.packageManager.getServiceInfo(service, 0).exported)
    }

    /** When Android refuses, the refresh goes on, and a later one asks again. */
    @Test
    fun goesOnWhenAndroidRefuses() {
        val context = RefusingContext(application)
        val guard = ServiceRefreshGuard(context)
        guard.hold().close()
        assertNull(shadowOf(application).nextStoppedService)

        context.isRefusing = false
        guard.hold().close()
        assertNotNull(shadowOf(application).nextStartedService)
        assertNotNull(shadowOf(application).nextStoppedService)
    }
}

/**
 * An app that Android does not let start a service, as when it has been closed for a while.
 *
 * @param application the real app.
 */
private class RefusingContext(application: Application) : ContextWrapper(application) {
    /** Whether Android refuses now. */
    var isRefusing: Boolean = true

    override fun getApplicationContext(): Context = this

    override fun startService(service: Intent?): ComponentName? {
        check(!isRefusing) { "Not allowed to start service" }
        return super.startService(service)
    }
}
