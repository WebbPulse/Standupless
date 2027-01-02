package dev.standupless.api

/**
 * Why a refresh did not say whether the session goes on. It does not mean that it is over.
 *
 * Messages hold a status or a class name at most, so they are safe to log.
 *
 * @property mayHaveUsedToken whether the server may have used up the token that was sent.
 * @param message what went wrong.
 */
public sealed class RefreshException(message: String, public val mayHaveUsedToken: Boolean) :
    Exception(message) {
    /**
     * No answer arrived.
     *
     * @param reason the class of the network error.
     */
    public class NoAnswer(reason: String) :
        RefreshException("No answer to the refresh: $reason", mayHaveUsedToken = true)

    /**
     * The server failed while it was answering.
     *
     * @property status the HTTP status.
     */
    public class ServerFailure(public val status: Int) :
        RefreshException("The refresh failed, HTTP $status", mayHaveUsedToken = true)

    /** The server accepted the token, but its answer had no usable tokens in it. */
    public class UnusableAnswer :
        RefreshException("The refresh answered no usable tokens", mayHaveUsedToken = true)

    /**
     * The request was turned away for a reason that does not concern the session.
     *
     * @property status the HTTP status.
     */
    public class Refused(public val status: Int) :
        RefreshException("The refresh was refused, HTTP $status", mayHaveUsedToken = false)
}
