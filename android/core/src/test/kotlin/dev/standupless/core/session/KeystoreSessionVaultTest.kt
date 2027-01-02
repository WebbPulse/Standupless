package dev.standupless.core.session

import java.io.File
import java.security.KeyStoreException
import java.security.ProviderException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Tests for the encrypted file that holds the session. */
class KeystoreSessionVaultTest {
    /** The folder that stands in for the app's own. */
    @get:Rule
    val folder: TemporaryFolder = TemporaryFolder()

    private val keys: FakeKeys = FakeKeys()
    private lateinit var file: File
    private lateinit var vault: KeystoreSessionVault

    /** Creates the vault. */
    @Before
    fun createVault() {
        file = File(folder.root, "session")
        vault = KeystoreSessionVault(file, keys)
    }

    /** A session survives a restart, and its token is not readable in the file. */
    @Test
    fun keepsTheSessionEncrypted() {
        assertNull(vault.load())
        vault.replace(session("one", "secret"))
        val stored = KeystoreSessionVault(file, keys).load()
        assertEquals("one", stored?.id)
        assertEquals("wp_refresh=secret", stored?.refreshToken?.cookie)
        assertFalse(file.readText().contains("secret"))
        assertEquals(listOf("session"), folder.root.list().orEmpty().toList())
    }

    /** Each sign-in gets its own key, so nothing can open an earlier session's file again. */
    @Test
    fun changesTheKeyWithEachSignIn() {
        vault.replace(session("one", "first"))
        val earlier = file.readText()
        vault.replace(session("two", "second"))
        file.writeText(earlier)
        assertNull(vault.load())
    }

    /** A late token of an earlier session cannot overwrite the current one. */
    @Test
    fun updatesOnlyTheStoredSession() {
        vault.replace(session("two", "second"))
        assertFails<SessionStorageException> { vault.update(session("one", "late")) }
        assertEquals("wp_refresh=second", vault.load()?.refreshToken?.cookie)
        vault.update(session("two", "third"))
        assertEquals("wp_refresh=third", vault.load()?.refreshToken?.cookie)

        vault.remove("two")
        assertFails<SessionStorageException> { vault.update(session("two", "late")) }
        assertFalse(file.exists())
    }

    /** Removing one session leaves another alone. */
    @Test
    fun removesOnlyTheGivenSession() {
        vault.replace(session("two", "second"))
        vault.remove("one")
        assertNotNull(vault.load())
        vault.remove("two")
        vault.remove("two")
        assertNull(vault.load())
    }

    /** Without its key the session is gone for good, so the app offers sign-in. */
    @Test
    fun forgetsASessionWhoseKeyIsLost() {
        vault.replace(session("one", "first"))
        keys.key = null
        assertNull(vault.load())
        assertFalse(file.exists())
        vault.replace(session("two", "second"))
        assertEquals("two", vault.load()?.id)
    }

    /** A key that is lost while the app runs does not cost the session. */
    @Test
    fun savesWithANewKeyWhenTheOldOneIsLost() {
        vault.replace(session("one", "first"))
        keys.key = null
        vault.update(session("one", "second"))
        assertEquals("wp_refresh=second", vault.load()?.refreshToken?.cookie)
    }

    /** A file that is damaged or was changed can never be read, so it is removed. */
    @Test
    fun forgetsADamagedSession() {
        vault.replace(session("one", "first"))
        val changed = file.readText().replace("one", "two")
        listOf("", "garbage", "a\nb\n*", "one\n\n", changed).forEach { text ->
            file.writeText(text)
            assertNull(vault.load())
            assertFalse(file.exists())
        }
    }

    /** A Keystore that fails for now does not sign the person out, and signing in still works. */
    @Test
    fun keepsASessionThatCannotBeReadNow() {
        vault.replace(session("one", "first"))
        listOf(KeyStoreException("secret"), ProviderException("secret")).forEach { error ->
            keys.failure = error
            val failure = assertFails<SessionStorageException> { vault.load() }
            assertFalse(failure.toString().contains("secret"))
            assertNull(failure.cause)
            assertTrue(file.exists())
        }
        keys.failure = null
        assertEquals("one", vault.load()?.id)

        keys.failure = KeyStoreException()
        vault.replace(session("two", "second"))
        keys.failure = null
        assertEquals("two", vault.load()?.id)
    }

    /**
     * Creates a session.
     *
     * @param id the session's id.
     * @param token the value of its refresh token.
     * @return the session.
     */
    private fun session(id: String, token: String): StoredSession =
        StoredSession(id, refreshToken(token))
}
