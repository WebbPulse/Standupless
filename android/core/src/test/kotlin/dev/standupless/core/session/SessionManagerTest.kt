package dev.standupless.core.session

import dev.standupless.api.ApiServer
import dev.standupless.api.RefreshAnswer
import dev.standupless.api.RefreshException
import java.io.File
import java.security.KeyStoreException
import kotlin.time.Duration.Companion.seconds
import kotlin.time.measureTime
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Tests for a session's life, from sign-in through its refreshes to sign-out. */
class SessionManagerTest {
    /** The folder that stands in for the app's own. */
    @get:Rule
    val folder: TemporaryFolder = TemporaryFolder()

    private val keys: FakeKeys = FakeKeys()
    private lateinit var file: File

    /** Chooses where the session is kept. */
    @Before
    fun chooseFile() {
        file = File(folder.root, "session")
    }

    /** The new token is saved before the refresh returns, so a restart goes on from it. */
    @Test
    fun savesTheNewTokenBeforeReturningIt() = runBlocking {
        val server = FakeServer { count -> renewed("$count") }
        val tokens = signIn(server).store
        assertEquals("access-first", tokens.accessToken()?.value)

        assertEquals("access-0", tokens.refreshAccessToken()?.value)
        assertEquals("wp_refresh=refresh-0", storedCookie())
        assertEquals("access-0", tokens.accessToken()?.value)

        val restored = checkNotNull(manager(server).restore()).store
        assertEquals("access-1", restored.accessToken()?.value)
        assertEquals(listOf("wp_refresh=first", "wp_refresh=refresh-0"), server.refreshed)
    }

    /** A token that was not saved is not used, and the next call saves it without a refresh. */
    @Test
    fun withholdsATokenThatWasNotSaved() {
        val server = FakeServer { count -> renewed("$count") }
        val tokens = runBlocking { signIn(server) }.store
        keys.failure = KeyStoreException()
        assertFails<SessionStorageException> { tokens.refreshAccessToken() }
        assertFails<SessionStorageException> { tokens.accessToken() }

        keys.failure = null
        assertEquals("wp_refresh=first", storedCookie())
        assertEquals("access-0", runBlocking { tokens.accessToken() }?.value)
        assertEquals("wp_refresh=refresh-0", storedCookie())
        assertEquals(1, server.refreshed.size)
    }

    /** Everyone who asks at the same time shares one refresh. */
    @Test
    fun sharesOneRefresh() = runBlocking {
        val gate = CompletableDeferred<Unit>()
        val server =
            FakeServer { count ->
                gate.await()
                renewed("$count")
            }
        val tokens = signIn(server).store
        val waiting = List(8) { async(Dispatchers.Default) { tokens.refreshAccessToken()?.value } }
        delay(100)
        gate.complete(Unit)
        assertEquals(List(8) { "access-0" }, waiting.awaitAll())
        assertEquals(1, server.refreshed.size)
    }

    /** Opening the stored session twice gives the same one, so its refreshes cannot overlap. */
    @Test
    fun opensASessionOnlyOnce() = runBlocking {
        signIn(FakeServer())
        val manager = manager(FakeServer())
        assertNull(manager.current.value)
        val session = manager.restore()
        assertNotNull(session)
        assertSame(session, manager.restore())
        assertSame(session, manager.current.value)
    }

    /** A signed-out session never comes back, not even for a request that was just refused. */
    @Test
    fun neverRevivesASignedOutSession() = runBlocking {
        val server = FakeServer()
        val manager = manager(server)
        val session = manager.signIn("access-first", refreshToken("first"))
        session.signOut()
        assertNull(session.store.refreshAccessToken())
        assertNull(session.store.accessToken())
        assertNull(manager.current.value)
        assertFalse(file.exists())
        assertEquals(emptyList<String>(), server.refreshed)
        assertEquals(listOf("wp_refresh=first"), server.signedOut)
    }

    /** A refresh that ends after the sign-out is dropped, and ended on the server too. */
    @Test
    fun dropsARefreshThatEndsAfterTheSignOut() = runBlocking {
        val started = CompletableDeferred<Unit>()
        val gate = CompletableDeferred<Unit>()
        val server = gatedServer(started, gate)
        val session = signIn(server)
        val late = async(Dispatchers.Default) { session.store.refreshAccessToken() }
        started.await()
        server.onSignOut = {
            gate.complete(Unit)
            true
        }
        session.signOut()
        assertNull(late.await())
        assertFalse(file.exists())
        assertEquals(listOf("wp_refresh=first", "wp_refresh=refresh-0"), server.signedOut)
    }

    /** A refresh for one account that ends after another signed in leaves that one alone. */
    @Test
    fun keepsALateRefreshAwayFromTheNextAccount() = runBlocking {
        val started = CompletableDeferred<Unit>()
        val gate = CompletableDeferred<Unit>()
        val server = gatedServer(started, gate)
        val manager = manager(server)
        val first = manager.signIn("access-first", refreshToken("first"))
        val late = async(Dispatchers.Default) { first.store.refreshAccessToken() }
        started.await()
        val second = manager.signIn("access-second", refreshToken("second"))
        gate.complete(Unit)
        assertNull(late.await())

        assertNotEquals(first.id, second.id)
        assertSame(second, manager.current.value)
        assertEquals("wp_refresh=second", storedCookie())
        val token = second.store.accessToken()
        assertEquals("access-second", token?.value)
        assertEquals(second.id, token?.sessionId)
        assertNull(first.store.accessToken())
    }

    /** A refresh finishes and saves even when whoever asked for it has gone. */
    @Test
    fun finishesARefreshWhoseCallerLeft() = runBlocking {
        val started = CompletableDeferred<Unit>()
        val gate = CompletableDeferred<Unit>()
        val tokens = signIn(gatedServer(started, gate)).store
        val caller = launch(Dispatchers.Default) { tokens.refreshAccessToken() }
        started.await()
        caller.cancelAndJoin()
        gate.complete(Unit)
        withTimeout(5.seconds) {
            while (storedCookie() != "wp_refresh=refresh-0") delay(10)
        }
    }

    /** After a lost answer the same token is sent once more, which the server allows at once. */
    @Test
    fun asksAgainAfterALostAnswer() = runBlocking {
        val server =
            FakeServer { count ->
                if (count == 0) throw RefreshException.NoAnswer("Timeout")
                renewed("$count")
            }
        assertEquals("access-1", signIn(server).store.refreshAccessToken()?.value)
        assertEquals(listOf("wp_refresh=first", "wp_refresh=first"), server.refreshed)
    }

    /** No network and other refusals are errors, not a sign-out. */
    @Test
    fun keepsTheSessionWhenTheServerCannotSay() {
        val failures = listOf(RefreshException.NoAnswer("Timeout"), RefreshException.Refused(429))
        failures.forEach { failure ->
            val session = runBlocking { signIn(FakeServer { throw failure }) }
            assertFails<RefreshException> { session.store.refreshAccessToken() }
            assertEquals("access-first", runBlocking { session.store.accessToken() }?.value)
            assertEquals("wp_refresh=first", storedCookie())
        }
    }

    /** A new session that cannot be saved is over on the server before the error arrives. */
    @Test
    fun signsOutASessionThatWasNotSaved() {
        keys.creationFailure = KeyStoreException()
        val server = FakeServer()
        val manager = manager(server)
        assertFails<SessionStorageException> {
            manager.signIn("access-first", refreshToken("first"))
        }
        assertEquals(listOf("wp_refresh=first"), server.signedOut)
        assertNull(manager.current.value)
        assertFalse(file.exists())
    }

    /** A stored session that was never restored is signed out when somebody signs in. */
    @Test
    fun signsOutAStoredSessionThatWasNeverRestored() = runBlocking {
        signIn(FakeServer())
        val server = FakeServer()
        manager(server).signIn("access-second", refreshToken("second"))
        assertEquals(listOf("wp_refresh=first"), server.signedOut)
        assertEquals("wp_refresh=second", storedCookie())
    }

    /** A stored session that cannot be read does not stand in the way of a sign-in. */
    @Test
    fun signsInOverASessionThatCannotBeRead() = runBlocking {
        signIn(FakeServer())
        val server = FakeServer()
        val manager = manager(server)
        keys.failure = KeyStoreException()
        assertFails<SessionStorageException> { manager.restore() }
        val session = manager.signIn("access-second", refreshToken("second"))
        assertSame(session, manager.current.value)
        assertEquals(emptyList<String>(), server.signedOut)

        keys.failure = null
        assertEquals("wp_refresh=second", storedCookie())
    }

    /** When the server ends the session, the app forgets it. */
    @Test
    fun forgetsASessionThatTheServerEnded() = runBlocking {
        val manager = manager(FakeServer { RefreshAnswer.Ended })
        val session = manager.signIn("access-first", refreshToken("first"))
        assertNull(session.store.refreshAccessToken())
        assertNull(session.store.accessToken())
        assertNull(manager.current.value)
        assertFalse(file.exists())
    }

    /** A sign-out that the server could not finish is sent again until it is confirmed. */
    @Test
    fun repeatsASignOutThatFailed() = runBlocking {
        val server = FakeServer()
        server.onSignOut = { server.signedOut.size > 1 }
        signIn(server).signOut()
        withTimeout(5.seconds) {
            while (server.signedOut.size < 2) delay(10)
        }
        delay(1500)
        assertEquals(List(2) { "wp_refresh=first" }, server.signedOut)
    }

    /** Signing out does not wait long for a server that does not answer. */
    @Test
    fun doesNotWaitLongForTheServer() = runBlocking {
        val server = FakeServer()
        server.onSignOut = { CompletableDeferred<Boolean>().await() }
        val session = signIn(server)
        assertTrue(measureTime { session.signOut() } < 5.seconds)
        assertFalse(file.exists())
    }

    /**
     * Creates a server whose refresh waits for the test.
     *
     * @param started completed when the refresh arrives.
     * @param gate lets it go on.
     * @return the server.
     */
    private fun gatedServer(
        started: CompletableDeferred<Unit>,
        gate: CompletableDeferred<Unit>,
    ): FakeServer = FakeServer { count ->
        started.complete(Unit)
        gate.await()
        renewed("$count")
    }

    /**
     * Starts the app on the test's storage.
     *
     * @param server the server.
     * @return what the app knows about its session.
     */
    private fun manager(server: FakeServer): SessionManager = SessionManager(
        ApiServer.fromOrigin("https://api.example.com"),
        KeystoreSessionVault(file, keys),
        FakeGuard(),
        server,
    )

    /**
     * Signs in on a fresh start of the app.
     *
     * @param server the server.
     * @return the session.
     */
    private suspend fun signIn(server: FakeServer): SignedInSession =
        manager(server).signIn("access-first", refreshToken("first"))

    /**
     * Reads the refresh token as the next launch would.
     *
     * @return its cookie, or `null` when there is no session.
     */
    private fun storedCookie(): String? =
        KeystoreSessionVault(file, keys).load()?.refreshToken?.cookie
}
