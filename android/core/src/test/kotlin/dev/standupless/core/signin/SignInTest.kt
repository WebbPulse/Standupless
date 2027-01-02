package dev.standupless.core.signin

import dev.standupless.api.ApiServer
import dev.standupless.api.HandoffException
import dev.standupless.api.SignInTokens
import dev.standupless.core.environment.AppEnvironment
import dev.standupless.core.environment.EnvironmentName
import dev.standupless.core.session.FakeGuard
import dev.standupless.core.session.FakeKeys
import dev.standupless.core.session.FakeServer
import dev.standupless.core.session.KeystoreSessionVault
import dev.standupless.core.session.SessionManager
import dev.standupless.core.session.SessionStorageException
import dev.standupless.core.session.SessionVault
import dev.standupless.core.session.refreshToken
import java.io.File
import java.security.KeyStoreException
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

private const val RETURN: String = "standupless://auth/handoff?code=code-1"

/** Tests for signing in through the browser. */
class SignInTest {
    /** The folder that stands in for the app's own. */
    @get:Rule
    val folder: TemporaryFolder = TemporaryFolder()

    private val keys: FakeKeys = FakeKeys()
    private val server: FakeServer = FakeServer()
    private var now: Long = 5_000

    @Volatile
    private var isRemovalBroken: Boolean = false
    private lateinit var sessions: SessionManager
    private lateinit var signIn: SignIn

    /** Starts the app with nobody signed in. */
    @Before
    fun startApp() {
        server.onRedeem = { SignInTokens("access-first", refreshToken("first")) }
        sessions = newSessions()
        signIn = newSignIn()
        signIn.restore()
        assertNull(settle().problem)
    }

    /** The page gets the challenge, and only the server gets the secret behind it. */
    @Test
    fun signsIn() {
        val page = signIn.start()
        signIn.finish(RETURN)
        assertNull(settle().problem)
        assertNotNull(sessions.current.value)

        val handoff = server.redeemed.single()
        assertEquals("code-1", handoff.code)
        assertEquals("standupless", handoff.scheme)
        val challenge = challengeOf(handoff.verifier)
        assertEquals(
            "https://standupless.dev/desktop-handoff" +
                "?code_challenge=$challenge&scheme=standupless&in-app=1",
            page,
        )
    }

    /** The challenge is the one that the PKCE standard gives as its example. */
    @Test
    fun hashesTheSecretAsTheStandardSays() {
        assertEquals(
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            challengeOf("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
        )
        assertTrue(Regex("[A-Za-z0-9_-]{43}").matches(newVerifier()))
        assertNotEquals(newVerifier(), newVerifier())
    }

    /** A return that nobody asked for does nothing, and neither does a second one. */
    @Test
    fun ignoresAReturnWithoutASignIn() {
        signIn.finish(RETURN)
        assertFalse(signIn.state.value.isBusy)
        signIn.start()
        signIn.finish(RETURN)
        settle()
        signIn.finish(RETURN)
        assertFalse(signIn.state.value.isBusy)
        assertEquals(1, server.redeemed.size)
    }

    /** Other addresses do nothing, and the sign-in can still finish. */
    @Test
    fun ignoresOtherAddresses() {
        signIn.start()
        val others =
            listOf(
                "standupless://auth/handoff",
                "standupless://auth/handoff?code=",
                "standupless://auth/handoff?code=a&code=b",
                "standupless://auth/handoff?code=a#b",
                "standupless://auth/handoff/?code=a",
                "standupless-staging://auth/handoff?code=a",
                "https://standupless.dev/w/acme/issues/ABC-1",
                "$RETURN${"a".repeat(128)}",
            )
        others.forEach(signIn::finish)
        assertFalse(signIn.state.value.isBusy)
        signIn.finish(RETURN)
        settle()
        assertEquals(listOf("code-1"), server.redeemed.map { it.code })
    }

    /** A code is sent once, whatever comes of it, and the next try has a new secret. */
    @Test
    fun neverSendsACodeTwice() {
        val problems =
            mapOf(
                HandoffException.CodeRefused() to SignInProblem.EXPIRED,
                HandoffException.NoAnswer("Timeout") to SignInProblem.OFFLINE,
                HandoffException.Refused(503) to SignInProblem.SERVER,
                HandoffException.UnusableAnswer() to SignInProblem.SERVER,
            )
        problems.forEach { (error, problem) ->
            server.onRedeem = { throw error }
            signIn.start()
            signIn.finish(RETURN)
            assertEquals(problem, settle().problem)
            signIn.finish(RETURN)
            assertFalse(signIn.state.value.isBusy)
        }
        assertEquals(4, server.redeemed.map { it.verifier }.toSet().size)
        assertEquals(4, server.redeemed.size)
        signIn.start()
        assertNull(signIn.state.value.problem)
    }

    /** A return that took too long is not redeemed. */
    @Test
    fun refusesALateReturn() {
        signIn.start()
        now += 10.minutes.inWholeMilliseconds + 1
        signIn.finish(RETURN)
        assertEquals(SignInProblem.EXPIRED, settle().problem)
        assertEquals(0, server.redeemed.size)
    }

    /** The sign-in goes on after Android stopped the app behind the browser. */
    @Test
    fun goesOnAfterTheAppWasStopped() {
        val page = signIn.start()
        val saved = checkNotNull(signIn.save())
        signIn = newSignIn()
        signIn.resume(saved)
        signIn.finish(RETURN)
        settle()
        assertTrue(page.contains(challengeOf(server.redeemed.single().verifier)))
        assertNull(signIn.save())
    }

    /** The app stays busy between opening the stored session and redeeming a code after it. */
    @Test
    fun staysBusyWhileAStepIsWaiting() {
        val first = CompletableDeferred<SignInTokens>()
        val second = CompletableDeferred<SignInTokens>()
        val isSecondSent = CompletableDeferred<Unit>()
        server.onRedeem = {
            if (server.redeemed.size == 1) {
                first.await()
            } else {
                isSecondSent.complete(Unit)
                second.await()
            }
        }
        signIn.start()
        signIn.finish(RETURN)
        signIn.restore()
        signIn.start()
        signIn.finish(RETURN)
        first.complete(SignInTokens("access-first", refreshToken("first")))
        runBlocking { withTimeout(5.seconds) { isSecondSent.await() } }
        assertTrue(signIn.state.value.isBusy)

        second.complete(SignInTokens("access-second", refreshToken("second")))
        assertNull(settle().problem)
        assertEquals(2, server.redeemed.size)
    }

    /** Saved state never replaces a newer sign-in, and damaged state is ignored. */
    @Test
    fun keepsTheNewestSignIn() {
        signIn.start()
        val old = checkNotNull(signIn.save())
        signIn.start()
        val newest = signIn.save()
        assertNotEquals(old, newest)
        signIn.resume(old)
        assertEquals(newest, signIn.save())

        signIn = newSignIn()
        listOf("", "1", "x $old", "$old ").forEach(signIn::resume)
        assertNull(signIn.save())
    }

    /** Without a browser the sign-in is given up. */
    @Test
    fun reportsAMissingBrowser() {
        signIn.start()
        signIn.reportNoBrowser()
        assertEquals(SignInProblem.NO_BROWSER, signIn.state.value.problem)
        assertNull(signIn.save())
    }

    /** A session that the device cannot save is reported, and over on the server. */
    @Test
    fun reportsASessionThatWasNotSaved() {
        keys.creationFailure = KeyStoreException()
        signIn.start()
        signIn.finish(RETURN)
        assertEquals(SignInProblem.NOT_SAVED, settle().problem)
        assertNull(sessions.current.value)
        assertEquals(listOf("wp_refresh=first"), server.signedOut)
    }

    /** Signing out ends the session on the device and on the server. */
    @Test
    fun signsOut() {
        signInFully()
        signIn.signOut()
        assertEquals(SignInState(), settle())
        assertNull(sessions.current.value)
        assertEquals(listOf("wp_refresh=first"), server.signedOut)
        assertNull(runBlocking { newSessions().restore() })
    }

    /** A session that stays on the device is never hidden, and can be removed later. */
    @Test
    fun saysThatASessionIsStillStored() {
        signInFully()
        isRemovalBroken = true
        signIn.signOut()
        assertTrue(settle().isSignOutUnfinished)
        assertNull(sessions.current.value)
        signIn.start()
        signIn.reportNoBrowser()
        assertTrue(signIn.state.value.isSignOutUnfinished)

        signIn.signOut()
        assertTrue(settle().isSignOutUnfinished)
        isRemovalBroken = false
        signIn.signOut()
        assertEquals(SignInState(), settle())
        assertNull(runBlocking { newSessions().restore() })
        assertEquals(listOf("wp_refresh=first"), server.signedOut)
    }

    /** A new sign-in takes the place of a session that could not be removed. */
    @Test
    fun replacesALeftoverSession() {
        signInFully()
        isRemovalBroken = true
        signIn.signOut()
        assertTrue(settle().isSignOutUnfinished)
        signInFully()
        assertEquals(SignInState(), signIn.state.value)
        assertNotNull(sessions.current.value)
    }

    /** A stored session that cannot be read now can be opened later. */
    @Test
    fun triesToOpenTheStoredSessionAgain() {
        signIn.start()
        signIn.finish(RETURN)
        settle()
        sessions = newSessions()
        signIn = newSignIn()
        keys.failure = KeyStoreException()
        signIn.restore()
        assertEquals(SignInProblem.NOT_READ, settle().problem)

        keys.failure = null
        signIn.restore()
        assertNull(settle().problem)
        assertNotNull(sessions.current.value)
    }

    /**
     * Waits until the app is no longer busy.
     *
     * @return what the sign-in screen shows then.
     */
    private fun settle(): SignInState = runBlocking {
        withTimeout(5.seconds) { signIn.state.first { state -> !state.isBusy } }
    }

    /** Signs in, and waits until it is done. */
    private fun signInFully() {
        signIn.start()
        signIn.finish(RETURN)
        assertNull(settle().problem)
    }

    /**
     * Opens the test's storage as a fresh start of the app does.
     *
     * @return what knows who is signed in.
     */
    private fun newSessions(): SessionManager = SessionManager(
        ApiServer.fromOrigin("https://api.standupless.dev"),
        StuckVault(KeystoreSessionVault(File(folder.root, "session"), keys)),
        FakeGuard(),
        server,
    )

    /**
     * Creates the sign-in as a fresh start of the app does.
     *
     * @return the sign-in.
     */
    private fun newSignIn(): SignIn {
        val environment =
            AppEnvironment(
                name = EnvironmentName.PRODUCTION,
                appHost = "standupless.dev",
                urlScheme = "standupless",
                apiBaseUrl = "https://api.standupless.dev",
            )
        return SignIn(environment, sessions, server) { now }
    }

    /**
     * A vault that a test can keep from removing sessions.
     *
     * @param vault does all else.
     */
    private inner class StuckVault(private val vault: SessionVault) : SessionVault by vault {
        override fun remove(id: String) {
            if (isRemovalBroken) throw SessionStorageException("remove", "Stuck")
            vault.remove(id)
        }
    }
}
