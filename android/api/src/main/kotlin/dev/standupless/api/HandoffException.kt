package dev.standupless.api

/**
 * Why a browser sign-in gave no session. Only a new sign-in helps, because the code may be used.
 *
 * Messages hold a status or a class name at most, so they are safe to log.
 *
 * @param message what went wrong.
 */
public sealed class HandoffException(message: String) : Exception(message) {
    /**
     * No answer arrived.
     *
     * @param reason the class of the network error.
     */
    public class NoAnswer(reason: String) : HandoffException("No answer to the sign-in: $reason")

    /** The code is expired, already used or not meant for this app. */
    public class CodeRefused : HandoffException("The sign-in code was refused")

    /**
     * The server failed, or turned the request away for another reason.
     *
     * @property status the HTTP status.
     */
    public class Refused(public val status: Int) :
        HandoffException("The sign-in was refused, HTTP $status")

    /** The server accepted the code, but its answer had no usable tokens in it. */
    public class UnusableAnswer : HandoffException("The sign-in answered no usable tokens")
}
