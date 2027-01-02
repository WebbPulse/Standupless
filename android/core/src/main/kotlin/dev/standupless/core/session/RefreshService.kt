package dev.standupless.core.session

import android.app.Service
import android.content.Intent
import android.os.IBinder

/**
 * Does nothing itself. While it is started, Android does not count the app as cached, and it only
 * freezes cached apps.
 */
internal class RefreshService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_NOT_STICKY
}
