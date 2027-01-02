package dev.standupless.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge

/** The app's only activity, which hosts every Compose screen. */
class MainActivity : ComponentActivity() {
    /**
     * Draws the root screen behind the system bars.
     *
     * @param savedInstanceState the state Android kept from an earlier instance, if any.
     */
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { RootScreen(environment = buildEnvironment) }
    }
}
