package dev.standupless.api.http

import dev.standupless.api.AccessToken
import dev.standupless.api.AccessTokenSource
import dev.standupless.api.ApiException
import dev.standupless.api.ApiServer
import dev.standupless.api.model.ErrorResponse
import java.io.IOException
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.serialization.DeserializationStrategy
import okhttp3.Call
import okhttp3.Callback
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

private val METHODS_WITH_BODY: Set<String> = setOf("PATCH", "POST", "PUT")

/**
 * Creates the HTTP client for one session.
 *
 * It keeps no cookies, which would mix in the web sign-in's, and no cache, which would outlive the
 * session on disk.
 *
 * @param server the only server it may reach.
 * @return the client.
 */
internal fun httpClient(server: ApiServer): OkHttpClient = OkHttpClient.Builder()
    .cookieJar(CookieJar.NO_COOKIES)
    .cache(null)
    .followSslRedirects(false)
    .addInterceptor(ExtraCookieSender(server))
    .addNetworkInterceptor(RedirectGuard(server))
    .build()

/**
 * Sends one session's requests.
 *
 * Every request goes to the API's own origin with the session's token. A request that the API
 * refuses with a 401 is sent once more with a newer token.
 *
 * @param server the API.
 * @param sessionId the session whose tokens may be used.
 * @param tokens where access tokens come from.
 */
internal class ApiTransport(
    private val server: ApiServer,
    sessionId: String,
    tokens: AccessTokenSource,
) {
    private val client: OkHttpClient = httpClient(server)
    private val tokens: SessionTokens = SessionTokens(sessionId, tokens)

    /**
     * Sends a request whose answer has no content.
     *
     * @param request the request.
     * @throws ApiException when the request did not succeed.
     */
    suspend fun send(request: ApiRequest) {
        withContext(Dispatchers.Default) { exchange(request) }
    }

    /**
     * Sends a request and reads its answer.
     *
     * @param T the type of the answer.
     * @param request the request.
     * @param deserializer reads the answer.
     * @return the answer.
     * @throws ApiException when the request did not succeed or the answer cannot be read.
     */
    suspend fun <T> read(request: ApiRequest, deserializer: DeserializationStrategy<T>): T =
        withContext(Dispatchers.Default) {
            val answer = exchange(request)
            try {
                apiJson.decodeFromString(deserializer, answer.body)
            } catch (_: IllegalArgumentException) {
                throw ApiException.UnreadableAnswer(deserializer.descriptor.serialName)
            }
        }

    /**
     * Sends a request, and sends it once more when its token was refused.
     *
     * @param request the request.
     * @return the successful answer.
     * @throws ApiException when there is none.
     */
    private suspend fun exchange(request: ApiRequest): Answer {
        val unsigned = httpRequest(request)
        val token = tokens.current()
        val first = client.newCall(unsigned.signedWith(token)).answer(::readAnswer)
        val newToken =
            if (first.status == 401 && token != null) tokens.replacing(token) else null
        val last =
            if (newToken == null) {
                first
            } else {
                client.newCall(unsigned.signedWith(newToken)).answer(::readAnswer)
            }
        if (last.status !in 200..299) throw last.failure()
        return last
    }

    /**
     * Turns an API call into an HTTP request without a token.
     *
     * @param request the call.
     * @return the HTTP request.
     */
    private fun httpRequest(request: ApiRequest): Request {
        val content = request.body ?: if (request.method in METHODS_WITH_BODY) "" else null
        val body = content?.let { json -> JsonBody(json, isSentOnce = request.method == "POST") }
        return Request.Builder()
            .url(url(request))
            .header("Accept", "application/json")
            .method(request.method, body)
            .build()
    }

    /**
     * Builds the address of an API call.
     *
     * @param request the call.
     * @return the address, which is always on the API's origin.
     * @throws IllegalArgumentException when a segment is empty or would lead to another path, as
     * `..` does.
     */
    private fun url(request: ApiRequest): HttpUrl {
        val builder = server.url.newBuilder()
        request.path.forEach(builder::addPathSegment)
        request.query.forEach { (name, values) ->
            values.forEach { value -> builder.addQueryParameter(name, value) }
        }
        val url = builder.build()
        require("" !in request.path && url.pathSegments == request.path) {
            "An id cannot be part of a path"
        }
        return url
    }
}

/**
 * An answer whose body has been read.
 *
 * @property status the HTTP status.
 * @property retryAfter how long the API asks to wait, if it does.
 * @property body the body's text.
 */
private class Answer(val status: Int, val retryAfter: Duration?, val body: String) {
    /**
     * Turns an unsuccessful answer into an error.
     *
     * @return the error for the answer's status.
     */
    fun failure(): ApiException {
        val error = readError()
        return when (status) {
            401 -> ApiException.Unauthorized(error)
            429 -> ApiException.RateLimited(retryAfter, error)
            in 300..399 -> ApiException.RedirectRefused(status)
            in 500..599 -> ApiException.Server(status, error)
            else -> ApiException.Rejected(status, error)
        }
    }

    /**
     * Reads what the API says went wrong.
     *
     * @return the error, or `null` when something other than the API answered, such as a proxy.
     */
    private fun readError(): ErrorResponse? = try {
        apiJson.decodeFromString(ErrorResponse.serializer(), body)
    } catch (_: IllegalArgumentException) {
        null
    }
}

/**
 * Adds the token to a copy of a request.
 *
 * @param token the token, or `null` to send the request unsigned.
 * @return the copy.
 */
private fun Request.signedWith(token: AccessToken?): Request {
    if (token == null) return this
    return newBuilder().header("Authorization", "Bearer ${token.value}").build()
}

/**
 * Sends a call without blocking, and cancels it with the coroutine.
 *
 * @param T what is read from the answer.
 * @param read reads the answer, whatever its status.
 * @return what was read.
 * @throws ApiException when there was no complete answer.
 */
internal suspend fun <T> Call.answer(read: (Response) -> T): T =
    suspendCancellableCoroutine { continuation ->
        continuation.invokeOnCancellation { cancel() }
        enqueue(
            object : Callback {
                override fun onFailure(call: Call, e: IOException) {
                    continuation.resumeWithException(ApiException.Connection(e))
                }

                override fun onResponse(call: Call, response: Response) {
                    val answer =
                        try {
                            response.use(read)
                        } catch (error: IOException) {
                            continuation.resumeWithException(ApiException.Connection(error))
                            return
                        }
                    continuation.resume(answer)
                }
            },
        )
    }

/**
 * Reads the whole of an answer.
 *
 * @param response the answer as OkHttp gives it.
 * @return the answer.
 * @throws IOException when the connection breaks first.
 */
private fun readAnswer(response: Response): Answer {
    val seconds = response.header("Retry-After")?.toLongOrNull()?.takeIf { it >= 0 }
    return Answer(response.code, seconds?.seconds, response.body.string())
}
