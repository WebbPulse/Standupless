package dev.standupless.core.session

import android.content.Context
import android.content.Intent
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Protects refreshes with a started service, which needs no permission and shows nothing.
 *
 * Android allows it while the app is open and for a few minutes after. Use one for the whole app.
 *
 * @param context any context of the app.
 */
public class ServiceRefreshGuard(context: Context) : RefreshGuard {
    private val application: Context = context.applicationContext
    private val service: Intent = Intent(application, RefreshService::class.java)
    private var holds: Int = 0

    override fun hold(): AutoCloseable {
        if (!start()) return AutoCloseable {}
        val isHeld = AtomicBoolean(true)
        return AutoCloseable { if (isHeld.getAndSet(false)) release() }
    }

    /**
     * Starts the service, or keeps it started for one more refresh.
     *
     * @return whether Android allowed it.
     */
    @Synchronized
    private fun start(): Boolean = try {
        application.startService(service)
        holds += 1
        true
    } catch (_: IllegalStateException) {
        false
    } catch (_: SecurityException) {
        false
    }

    /** Stops the service once no refresh needs it. */
    @Synchronized
    private fun release() {
        holds -= 1
        if (holds == 0) application.stopService(service)
    }
}
