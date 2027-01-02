package dev.standupless.core.signin

private val SAVED: Regex = Regex("([0-9]{1,18}) ([A-Za-z0-9_-]{43})")

/**
 * A browser sign-in that has not come back yet.
 *
 * @property startedAt when the page was opened, in milliseconds since the device started.
 * @property verifier the secret that the page's code is bound to.
 */
internal class PendingSignIn(val startedAt: Long, val verifier: String) {
    /**
     * Writes the sign-in as text, to survive the app being stopped while the browser is open.
     *
     * @return the text, which holds the secret.
     */
    fun save(): String = "$startedAt $verifier"

    /** Reads sign-ins. */
    companion object {
        /**
         * Reads back a saved sign-in.
         *
         * @param text what [save] gave.
         * @return the sign-in, or `null` when the text is not one.
         */
        fun parse(text: String): PendingSignIn? {
            val (startedAt, verifier) = SAVED.matchEntire(text)?.destructured ?: return null
            return PendingSignIn(startedAt.toLong(), verifier)
        }
    }
}
