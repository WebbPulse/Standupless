package dev.standupless.core.signin

import dev.standupless.api.Handoff
import dev.standupless.api.HandoffException
import dev.standupless.api.SessionService
import dev.standupless.core.environment.AppEnvironment
import dev.standupless.core.session.SessionManager
import dev.standupless.core.session.SessionStorageException
import dev.standupless.core.session.SignedInSession
import java.net.URLEncoder
import java.util.concurrent.atomic.AtomicReference
import kotlin.time.Duration.Companion.minutes
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** How long a sign-in may take in the browser. */
private val LIFETIME: LongRange = 0..10.minutes.inWholeMilliseconds

private val CODE: Regex = Regex("[A-Za-z0-9_-]{1,128}")

/**
 * Opens the stored session, or signs in through the web app's own sign-in page.
 *
 * The page gives back a code that only this app can redeem, because it is bound to a secret that
 * never leaves the app. Use one for the whole app, so that a sign-in goes on when a screen closes.
 * The result is the session manager's current session.
 *
 * @param environment the environment to sign in to.
 * @param sessions where a new session goes.
 * @param service redeems the code.
 * @param clock tells the milliseconds since the device started, sleep included.
 */
public class SignIn(
    private val environment: AppEnvironment,
    private val sessions: SessionManager,
    private val service: SessionService,
    private val clock: () -> Long,
) {
    private val steps: Channel<suspend () -> SignInProblem?> = Channel(Channel.UNLIMITED)
    private val pending: AtomicReference<PendingSignIn?> = AtomicReference()
    private val progress: MutableStateFlow<SignInState> = MutableStateFlow(SignInState(true))
    private var unfinished: Int = 0

    @Volatile
    private var leftover: SignedInSession? = null

    /** What the sign-in screen shows. It is busy until [restore] is done. */
    public val state: StateFlow<SignInState> = progress.asStateFlow()

    init {
        CoroutineScope(SupervisorJob() + Dispatchers.Default).launch {
            for (step in steps) leave(step())
        }
    }

    /** Opens the session from the last launch. Call it at launch, and again to try again. */
    public fun restore() {
        enqueue {
            try {
                sessions.restore()
                null
            } catch (_: SessionStorageException) {
                SignInProblem.NOT_READ
            }
        }
    }

    /**
     * Starts a sign-in. An earlier one that has not come back can no longer finish.
     *
     * Nothing has to be called when the person closes the page. The address tells the web app that
     * an app opened it, so that the page offers no purchases.
     *
     * @return the address of the page to open in the browser.
     */
    public fun start(): String {
        val started = PendingSignIn(clock(), newVerifier())
        pending.set(started)
        progress.update { current -> current.copy(problem = null) }
        val challenge = challengeOf(started.verifier)
        val scheme = URLEncoder.encode(environment.urlScheme, "UTF-8")
        return "https://${environment.appHost}/desktop-handoff" +
            "?code_challenge=$challenge&scheme=$scheme&in-app=1"
    }

    /** Gives up the sign-in that just started, because no browser could open its page. */
    public fun reportNoBrowser() {
        pending.set(null)
        progress.update { current -> current.copy(problem = SignInProblem.NO_BROWSER) }
    }

    /**
     * Finishes the sign-in that is under way, and ignores every other address.
     *
     * @param address what opened the app. It may come from any app, and must never be logged.
     */
    public fun finish(address: String) {
        val start = "${environment.signInReturnUrl}?code="
        if (!address.startsWith(start)) return
        val code = address.removePrefix(start)
        if (!CODE.matches(code)) return
        val started = pending.getAndSet(null) ?: return
        enqueue { redeem(code, started) }
    }

    /**
     * Signs out. The app shows nobody signed in at once, and is busy until the session is removed.
     *
     * When it may still be stored, [state] says so, and calling this again tries to remove it again.
     */
    public fun signOut() {
        val shown = sessions.current.value
        enqueue {
            val leaving = shown ?: leftover
            try {
                leaving?.signOut()
                leftover = null
            } catch (_: SessionStorageException) {
                leftover = leaving
            }
            null
        }
    }

    /**
     * Writes down the sign-in that is under way.
     *
     * @return text for [resume], or `null` when there is none. It holds a secret, so keep it in
     * the activity's saved state only.
     */
    public fun save(): String? = pending.get()?.save()

    /**
     * Goes on with a sign-in from before Android stopped the app, unless there is a newer one.
     *
     * @param saved what [save] gave.
     */
    public fun resume(saved: String) {
        PendingSignIn.parse(saved)?.let { started -> pending.compareAndSet(null, started) }
    }

    /**
     * Does one step after the ones before it, and shows that the app is busy meanwhile.
     *
     * @param step does it, and says what went wrong, if anything.
     */
    private fun enqueue(step: suspend () -> SignInProblem?) {
        synchronized(steps) {
            unfinished++
            progress.update { current -> current.copy(isBusy = true, problem = null) }
        }
        steps.trySend(step)
    }

    /**
     * Shows how a step ended, or stays busy when another one is waiting.
     *
     * @param problem what went wrong, or `null`.
     */
    private fun leave(problem: SignInProblem?) {
        synchronized(steps) {
            unfinished--
            if (unfinished == 0) {
                progress.value =
                    SignInState(problem = problem, isSignOutUnfinished = leftover != null)
            }
        }
    }

    /**
     * Trades the code for a session. It is never tried twice, because the server takes it once.
     *
     * @param code the code.
     * @param started the sign-in that it belongs to.
     * @return what went wrong, or `null`.
     */
    private suspend fun redeem(code: String, started: PendingSignIn): SignInProblem? {
        if (clock() - started.startedAt !in LIFETIME) return SignInProblem.EXPIRED
        return try {
            val handoff = Handoff(code, started.verifier, environment.urlScheme)
            val tokens = service.redeem(handoff)
            sessions.signIn(tokens.accessToken, tokens.refreshToken)
            leftover = null
            null
        } catch (_: HandoffException.CodeRefused) {
            SignInProblem.EXPIRED
        } catch (_: HandoffException.NoAnswer) {
            SignInProblem.OFFLINE
        } catch (_: HandoffException) {
            SignInProblem.SERVER
        } catch (_: SessionStorageException) {
            SignInProblem.NOT_SAVED
        }
    }
}
