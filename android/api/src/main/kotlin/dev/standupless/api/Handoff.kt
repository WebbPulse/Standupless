package dev.standupless.api

/**
 * What the app trades for a session after somebody signed in through the browser.
 *
 * @property code the code that the browser came back with. The server takes it only once.
 * @property verifier the secret behind the challenge that the page was opened with.
 * @property scheme the custom scheme that the code came back on.
 */
public class Handoff(
    public val code: String,
    public val verifier: String,
    public val scheme: String,
) {
    /**
     * Describes the handoff without revealing it.
     *
     * @return the same text for every handoff.
     */
    override fun toString(): String = "Handoff(redacted)"
}
