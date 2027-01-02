package dev.standupless.app.navigation

import android.content.Intent
import android.os.Bundle
import androidx.core.net.toUri

private const val CUSTOM_TAB_SESSION: String = "android.support.customtabs.extra.SESSION"

/**
 * Asks the browser to show a page over the app, where the person's own sign-in on the web works.
 *
 * @param address the address of the page.
 * @return the intent. A browser without Custom Tabs opens the page normally.
 */
internal fun webPageIntent(address: String): Intent {
    val extras = Bundle()
    extras.putBinder(CUSTOM_TAB_SESSION, null)
    return Intent(Intent.ACTION_VIEW, address.toUri()).putExtras(extras)
}
