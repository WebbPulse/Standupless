package dev.standupless.api

import dev.standupless.api.model.ErrorResponse
import java.io.IOException
import kotlin.time.Duration

/**
 * Why a call did not get its answer.
 *
 * Messages hold a status and the API's error code at most, so they are safe to log.
 *
 * @param message what went wrong.
 * @param cause the error that led to this one, if any.
 */
public sealed class ApiException(message: String, cause: Throwable? = null) :
    Exception(message, cause) {
    /**
     * The API refused the request with a 401, and a new token did not help or there was none.
     *
     * @property error what the API said, when it could be read.
     */
    public class Unauthorized(public val error: ErrorResponse?) : ApiException(describe(401, error))

    /**
     * The API wants fewer requests.
     *
     * @property retryAfter how long to wait before the next request, when the API said so.
     * @property error what the API said, when it could be read.
     */
    public class RateLimited(public val retryAfter: Duration?, public val error: ErrorResponse?) :
        ApiException(describe(429, error))

    /**
     * The API failed, and the same request may work later.
     *
     * @property status the HTTP status, from 500 to 599.
     * @property error what the API said, when it could be read.
     */
    public class Server(public val status: Int, public val error: ErrorResponse?) :
        ApiException(describe(status, error))

    /**
     * The API understood the request and turned it down.
     *
     * @property status the HTTP status.
     * @property error what the API said, when it could be read.
     */
    public class Rejected(public val status: Int, public val error: ErrorResponse?) :
        ApiException(describe(status, error))

    /**
     * The answer was a redirect that the client does not follow, such as one to another server.
     *
     * @property status the HTTP status.
     */
    public class RedirectRefused(public val status: Int) :
        ApiException("Refused a redirect, HTTP $status")

    /**
     * The access token could not be read or refreshed, which does not mean the session is over.
     *
     * The token source's own error is left out, because it may quote an answer with a token in it.
     *
     * @param reason the class of the token source's error.
     * @property isOffline whether the server could not be reached, as when the device is offline.
     */
    public class TokenUnavailable(reason: String, public val isOffline: Boolean) :
        ApiException("Could not get an access token: $reason")

    /** Another session took the place of the one this client belongs to. */
    public class SessionReplaced : ApiException("The client's session is no longer the current one")

    /**
     * The API could not be reached, or the connection broke.
     *
     * @param cause the network error.
     */
    public class Connection(cause: IOException) : ApiException("Could not reach the API", cause)

    /**
     * The request succeeded, but its answer was not what the schema promises.
     *
     * The parser's own error is left out, because it may quote the answer.
     *
     * @param model the type the answer should have had.
     */
    public class UnreadableAnswer(model: String) :
        ApiException("Could not read the API's answer as $model")
}

/**
 * Describes an error answer without the parts that could be private.
 *
 * @param status the HTTP status.
 * @param error what the API said, when it could be read.
 * @return the status and the error code.
 */
private fun describe(status: Int, error: ErrorResponse?): String =
    listOfNotNull("HTTP $status", error?.errorCode).joinToString(" ")
