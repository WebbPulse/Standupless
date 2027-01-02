package dev.standupless.app

import android.annotation.SuppressLint
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import dev.standupless.api.ExtraCookies

private val gate: StagingGate =
    StagingGate(buildEnvironment.appHost) { url -> CookieManager.getInstance().getCookie(url) }

/** The cookies that staging's servers want on every request. */
internal val accessCookies: ExtraCookies = ExtraCookies(gate::headerFor)

/**
 * Shows the staging gate's own sign-in page until the gate is open, and then the app.
 *
 * @param content the app.
 */
@Composable
internal fun EnvironmentAccess(content: @Composable () -> Unit) {
    remember { gate.check() }
    val isOpen by gate.isOpen.collectAsState()
    if (isOpen) content() else StagingGatePage()
}

/**
 * The gate's page. The person signs in there themselves, and the app only reads the cookies.
 *
 * @param modifier the modifier for the page.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun StagingGatePage(modifier: Modifier = Modifier) {
    AndroidView(
        factory = { context ->
            WebView(context).apply {
                settings.javaScriptEnabled = true
                settings.domStorageEnabled = true
                webViewClient = StagingGateWatcher()
                loadUrl(gate.page)
            }
        },
        modifier = modifier.fillMaxSize().safeDrawingPadding(),
        onRelease = WebView::destroy,
    )
}

/** Looks at the gate whenever its page has loaded something. */
private class StagingGateWatcher : WebViewClient() {
    /**
     * Opens the gate once the page has its cookies.
     *
     * @param view the page's view.
     * @param url what was loaded.
     */
    override fun onPageFinished(view: WebView, url: String) {
        if (gate.check()) CookieManager.getInstance().flush()
    }
}
