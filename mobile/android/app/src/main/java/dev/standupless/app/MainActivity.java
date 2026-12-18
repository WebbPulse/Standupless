package dev.standupless.app;

import android.content.pm.ActivityInfo;
import android.os.Bundle;
import android.webkit.WebView;
import androidx.activity.EdgeToEdge;
import androidx.webkit.WebSettingsCompat;
import androidx.webkit.WebViewFeature;
import com.getcapacitor.BridgeActivity;

/**
 * The Standupless activity. It hosts the Capacitor web view on the hosted app
 * and lets that web view use passkeys for the site, which Android allows only
 * for the origins the app's Digital Asset Links verify. Sign-in itself happens in
 * a Custom Tab; this serves managing passkeys and step-up while signed in.
 */
public class MainActivity extends BridgeActivity {

    /** Locks phones to portrait, builds the bridge, then turns on WebAuthn where the WebView offers it. */
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        lockPhonesToPortrait();
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        enablePasskeys();
    }

    /** Requests portrait on phones and leaves tablets free to rotate. */
    private void lockPhonesToPortrait() {
        int smallestScreenWidthDp = getResources().getConfiguration().smallestScreenWidthDp;
        if (OrientationPolicy.locksToPortrait(smallestScreenWidthDp)) {
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
        }
    }

    /** Lets the web view call WebAuthn as this app, on WebViews that support it. */
    private void enablePasskeys() {
        if (bridge == null || !WebViewFeature.isFeatureSupported(WebViewFeature.WEB_AUTHENTICATION)) {
            return;
        }
        WebView webView = bridge.getWebView();
        WebSettingsCompat.setWebAuthenticationSupport(
            webView.getSettings(),
            WebSettingsCompat.WEB_AUTHENTICATION_SUPPORT_FOR_APP
        );
    }
}
