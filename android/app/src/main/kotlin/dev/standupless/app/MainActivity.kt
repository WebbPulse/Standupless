package dev.standupless.app

import android.content.ActivityNotFoundException
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import dev.standupless.app.navigation.webPageIntent
import dev.standupless.core.signin.SignIn

/** The name under which a sign-in is kept in the activity's saved state. */
internal const val SAVED_SIGN_IN: String = "sign-in"

/** The app's only activity, which hosts every Compose screen. */
class MainActivity : ComponentActivity() {
    private val app: StanduplessApplication
        get() = application as StanduplessApplication

    private val signIn: SignIn
        get() = app.signIn

    private val browser: ActivityResultLauncher<Intent> =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            finishSignIn(result.data)
        }

    /**
     * Draws the root screen behind the system bars.
     *
     * @param savedInstanceState the state Android kept from an earlier instance, if any.
     */
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        savedInstanceState?.getString(SAVED_SIGN_IN)?.let(signIn::resume)
        enableEdgeToEdge()
        setContent {
            RootScreen(
                environment = buildEnvironment,
                app = app,
                actions = RootActions(::openSignInPage, ::openWebPage),
            )
        }
    }

    /**
     * Takes the sign-in's return from a browser without an Auth Tab.
     *
     * The intent is not kept as the activity's own, because its address holds the code.
     *
     * @param intent what opened the app while it was running.
     */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        finishSignIn(intent)
    }

    /**
     * Keeps the sign-in that is under way, because Android may stop the app behind the browser.
     *
     * @param outState where to keep it. Android holds it in memory and never backs it up.
     */
    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString(SAVED_SIGN_IN, signIn.save())
    }

    /** Opens the sign-in page over the app. */
    private fun openSignInPage() {
        try {
            browser.launch(signInPageIntent(signIn.start(), buildEnvironment.urlScheme))
        } catch (_: ActivityNotFoundException) {
            signIn.reportNoBrowser()
        }
    }

    /**
     * Opens a page of the web app over this one.
     *
     * @param address the page's address.
     */
    private fun openWebPage(address: String) {
        try {
            startActivity(webPageIntent(address))
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, R.string.no_browser, Toast.LENGTH_LONG).show()
        }
    }

    /**
     * Hands a return to the sign-in, which ignores any other address.
     *
     * A closed page has no address. It does not end the sign-in, because a browser without an Auth
     * Tab reports a closed page on success too.
     *
     * @param intent what came back, if anything did.
     */
    private fun finishSignIn(intent: Intent?) {
        intent?.dataString?.let(signIn::finish)
    }
}
