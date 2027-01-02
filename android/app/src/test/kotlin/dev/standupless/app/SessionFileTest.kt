package dev.standupless.app

import android.app.Application
import dev.standupless.core.session.KeystoreSessionVault
import java.io.File
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** Tests for where the app keeps its session. */
@RunWith(RobolectricTestRunner::class)
class SessionFileTest {
    private val application: Application = RuntimeEnvironment.getApplication()

    /** The session is in the folder that no backup includes, and a damaged one is removed. */
    @Test
    fun keepsTheSessionOutOfBackups() {
        val file = File(application.noBackupFilesDir, "session")
        file.writeText("damaged")
        assertNull(KeystoreSessionVault(application).load())
        assertFalse(file.exists())
    }
}
