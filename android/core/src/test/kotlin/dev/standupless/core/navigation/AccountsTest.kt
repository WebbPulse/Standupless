package dev.standupless.core.navigation

import dev.standupless.core.session.FakeGuard
import dev.standupless.core.session.FakeKeys
import dev.standupless.core.session.FakeServer
import dev.standupless.core.session.KeystoreSessionVault
import dev.standupless.core.session.SessionStore
import dev.standupless.core.session.SignedInSession
import dev.standupless.core.session.StoredSession
import dev.standupless.core.session.refreshToken
import java.io.File
import kotlinx.coroutines.flow.MutableStateFlow
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Tests for following who is signed in. */
class AccountsTest {
    /** The folder that stands in for the app's own. */
    @get:Rule
    val folder: TemporaryFolder = TemporaryFolder()

    /** Each session gets its own account, and the one before it ends empty. */
    @Test
    fun followsTheSession() {
        val sessions = MutableStateFlow<SignedInSession?>(null)
        val accounts = Accounts(sessions, FakeLastWorkspaces())
        sessions.value = session("one")
        val first = checkNotNull(accounts.current.waitFor { it?.id == "one" })
        first.state.waitFor { it.open != null }

        sessions.value = session("two")
        accounts.current.waitFor { it?.id == "two" }
        assertEquals(AccountState(), first.state.value)

        sessions.value = null
        accounts.current.waitFor { it == null }
    }

    /**
     * Creates a session with one workspace.
     *
     * @param id the session's id.
     * @return the session.
     */
    private fun session(id: String): SignedInSession {
        val api = FakeApi()
        api.onWorkspaces = { listOf(workspace("a")) }
        val vault = KeystoreSessionVault(File(folder.root, "session"), FakeKeys())
        val stored = StoredSession(id, refreshToken(id))
        val store = SessionStore(stored, null, FakeServer(), vault, FakeGuard()) {}
        return SignedInSession(id, api, store)
    }
}
