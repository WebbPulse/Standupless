package dev.standupless.core.signin

/**
 * What the sign-in screen shows.
 *
 * @property isBusy whether the app is opening the stored session or finishing a sign-in.
 * @property problem why the last try did not work. Closing the browser is not a problem.
 * @property isSignOutUnfinished whether the last session may still be stored on the device. It then
 * comes back at the next launch, unless signing out again or signing in works.
 */
public data class SignInState(
    val isBusy: Boolean = false,
    val problem: SignInProblem? = null,
    val isSignOutUnfinished: Boolean = false,
)

/** Why somebody is still on the sign-in screen after trying. */
public enum class SignInProblem {
    /** The stored session could not be read now. Reading it again may work. */
    NOT_READ,

    /** No browser could open the sign-in page. */
    NO_BROWSER,

    /** The server could not be reached. */
    OFFLINE,

    /** The server was reached and gave no session. */
    SERVER,

    /** The sign-in took too long, or its code was refused. */
    EXPIRED,

    /** The sign-in worked, but the device could not save it, so it was signed out again. */
    NOT_SAVED,
}
