package dev.standupless.core.session

import dev.standupless.api.RefreshAnswer
import dev.standupless.api.RefreshException
import kotlin.time.Duration
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Tests for how long a refresh keeps the app running. */
class SessionStoreTest {
    private val guard: FakeGuard = FakeGuard()
    private val vault: WatchedVault = WatchedVault(guard)

    /** The app is kept running while the server answers and until the new token is saved. */
    @Test
    fun keepsTheAppRunningUntilTheTokenIsSaved() = runBlocking {
        var heldForTheServer = 0
        val store =
            open(
                FakeServer { count ->
                    heldForTheServer = guard.held
                    renewed("$count")
                },
            )
        assertEquals(0, guard.held)
        assertEquals("access-0", store.refreshAccessToken()?.value)
        assertEquals(1, heldForTheServer)
        assertEquals(1, vault.heldForTheSave)
        assertEquals(0, guard.held)
    }

    /** A refresh without an answer, or without a place to save it, lets the app go. */
    @Test
    fun letsTheAppGoAfterAFailure() {
        val unanswered = open(FakeServer { throw RefreshException.NoAnswer("Timeout") })
        assertFails<RefreshException> { unanswered.refreshAccessToken() }
        assertEquals(0, guard.held)

        vault.failure = SessionStorageException("save", "Test")
        val unsaved = open(FakeServer { count -> renewed("$count") })
        assertFails<SessionStorageException> { unsaved.refreshAccessToken() }
        assertEquals(1, vault.heldForTheSave)
        assertEquals(0, guard.held)
    }

    /** When the server ends the session, the app is let go too. */
    @Test
    fun letsTheAppGoWhenTheSessionEnds() = runBlocking {
        assertNull(open(FakeServer { RefreshAnswer.Ended }).refreshAccessToken())
        assertEquals(0, guard.held)
    }

    /** A refresh that takes too long lets the app go, and still finishes. */
    @Test
    fun letsTheAppGoAfterTheLimit() = runBlocking {
        val started = CompletableDeferred<Unit>()
        val gate = CompletableDeferred<Unit>()
        val server =
            FakeServer { count ->
                started.complete(Unit)
                gate.await()
                renewed("$count")
            }
        val store = open(server, holdLimit = 500.milliseconds)
        val slow = async(Dispatchers.Default) { store.refreshAccessToken()?.value }
        started.await()
        assertEquals(1, guard.held)
        withTimeout(5.seconds) {
            while (guard.held > 0) delay(10)
        }
        gate.complete(Unit)
        assertEquals("access-0", slow.await())
        assertEquals(0, guard.held)
    }

    /**
     * Opens a session that the test's guard protects.
     *
     * @param server the server.
     * @param holdLimit the longest that one refresh keeps the app running.
     * @return the session's store.
     */
    private fun open(server: FakeServer, holdLimit: Duration = 30.seconds): SessionStore =
        SessionStore(
            StoredSession("session", refreshToken("first")),
            "access-first",
            server,
            vault,
            guard,
            holdLimit,
        ) {}
}

/**
 * A vault that notes whether the app was kept running during a save.
 *
 * @param guard keeps the app running.
 */
private class WatchedVault(private val guard: FakeGuard) : SessionVault {
    /** How many refreshes kept the app running at the last save. */
    @Volatile
    var heldForTheSave: Int = 0

    /** What a save throws, if anything. */
    @Volatile
    var failure: SessionStorageException? = null

    override fun load(): StoredSession? = null

    override fun replace(session: StoredSession): Unit = Unit

    override fun update(session: StoredSession) {
        heldForTheSave = guard.held
        failure?.let { error -> throw error }
    }

    override fun remove(id: String): Unit = Unit
}
