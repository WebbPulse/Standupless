package dev.standupless.app

import android.content.Intent
import android.os.Bundle
import androidx.core.net.toUri

private const val CUSTOM_TAB_SESSION: String = "android.support.customtabs.extra.SESSION"
private const val LAUNCH_AUTH_TAB: String = "androidx.browser.auth.extra.LAUNCH_AUTH_TAB"
private const val REDIRECT_SCHEME: String = "androidx.browser.auth.extra.REDIRECT_SCHEME"

/**
 * Asks the browser to show a page in an Auth Tab, which gives its return only to this app.
 *
 * A browser that has no Auth Tab shows a Custom Tab, or else opens the page normally. The return
 * then arrives through the app's own link filter.
 *
 * @param page the address of the page.
 * @param returnScheme the custom scheme that the page returns on.
 * @return the intent, to be started for a result.
 */
internal fun signInPageIntent(page: String, returnScheme: String): Intent {
    val extras = Bundle()
    extras.putBinder(CUSTOM_TAB_SESSION, null)
    extras.putBoolean(LAUNCH_AUTH_TAB, true)
    extras.putString(REDIRECT_SCHEME, returnScheme)
    return Intent(Intent.ACTION_VIEW, page.toUri()).putExtras(extras)
}
