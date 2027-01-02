package dev.standupless.api

import dev.standupless.api.http.JsonBody
import dev.standupless.api.http.answer
import dev.standupless.api.http.apiJson
import dev.standupless.api.http.httpClient
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds
import kotlin.time.toJavaDuration
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import okhttp3.Call
import okhttp3.Cookie
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

private val SIGN_OUT_TIMEOUT: Duration = 30.seconds

/**
 * The error codes with which the server says that a session is over.
 *
 * Any other 401, such as one from a gateway or one about an old build, is not about the session.
 */
private val ENDED_CODES: Set<String> =
    setOf("NO_SESSION", "ACCOUNT_DELETED", "ACCOUNT_DISABLED", "ACCOUNT_IS_AGENT")

/**
 * Calls the sign-in service's routes that keep a session going and end it.
 *
 * Those routes are not in the API schema, so the generated client does not have them. They never
 * follow a redirect or repeat a request by themselves, because each request carries the refresh
 * token.
 *
 * @param server the server to call, and the only one that receives the refresh token.
 */
public class SessionApi(private val server: ApiServer) : SessionService {
    private val client: OkHttpClient =
        httpClient(server)
            .newBuilder()
            .followRedirects(false)
            .retryOnConnectionFailure(false)
            .build()

    override suspend fun refresh(token: RefreshToken, timeout: Duration): RefreshAnswer {
        val url = address("refresh").addQueryParameter("v", "2").build()
        val reply =
            try {
                call(url, token, timeout).answer(::readReply)
            } catch (error: ApiException.Connection) {
                throw RefreshException.NoAnswer(error.cause?.javaClass?.name.orEmpty())
            }
        return reply.toAnswer()
    }

    override suspend fun signOut(token: RefreshToken): Boolean = try {
        val call = call(address("logout").build(), token, SIGN_OUT_TIMEOUT)
        call.answer { response -> response.isSuccessful }
    } catch (_: ApiException.Connection) {
        false
    }

    /**
     * Starts the address of a sign-in route.
     *
     * @param route the last part of its path.
     * @return the address, to add a query to.
     */
    private fun address(route: String): HttpUrl.Builder =
        server.url.newBuilder().addPathSegments("api/auth/$route")

    /**
     * Prepares a request that carries the refresh token.
     *
     * @param url where to send it.
     * @param token the refresh token to send.
     * @param timeout how long to wait for the whole answer.
     * @return the call, which is not sent yet.
     */
    private fun call(url: HttpUrl, token: RefreshToken, timeout: Duration): Call {
        val limit = timeout.toJavaDuration()
        val request =
            Request.Builder()
                .url(url)
                .header("Accept", "application/json")
                .header("Cookie", token.cookie)
                .post(JsonBody("", isSentOnce = true))
                .build()
        return client
            .newBuilder()
            .callTimeout(limit)
            .connectTimeout(limit)
            .readTimeout(limit)
            .build()
            .newCall(request)
    }
}

/**
 * The parts of an answer that are read.
 *
 * @property status the HTTP status.
 * @property content the body, or `null` when it is not what the server promises.
 * @property refreshToken the refresh token it sets, if any.
 */
private class Reply(val status: Int, val content: Content?, val refreshToken: RefreshToken?) {
    /**
     * Works out what the server said.
     *
     * @return the new tokens, or that the session is over.
     * @throws RefreshException when the answer does not say either.
     */
    fun toAnswer(): RefreshAnswer = when {
        status == 200 -> renewed()
        status == 401 && content?.errorCode in ENDED_CODES -> RefreshAnswer.Ended
        status >= 500 -> throw RefreshException.ServerFailure(status)
        else -> throw RefreshException.Refused(status)
    }

    /**
     * Takes the tokens out of a successful answer.
     *
     * @return the new tokens.
     * @throws RefreshException when one of them is missing.
     */
    private fun renewed(): RefreshAnswer {
        val accessToken = content?.accessToken
        if (accessToken.isNullOrEmpty() || refreshToken == null) {
            throw RefreshException.UnusableAnswer()
        }
        return RefreshAnswer.Renewed(accessToken, refreshToken)
    }
}

/**
 * The body of an answer.
 *
 * @property accessToken the new access token, when the refresh succeeded.
 * @property errorCode the reason, when it was refused.
 */
@Serializable
private class Content(
    @SerialName("access_token") val accessToken: String? = null,
    @SerialName("error_code") val errorCode: String? = null,
)

/**
 * Reads an answer.
 *
 * @param response the answer as OkHttp gives it.
 * @return the parts of it that matter.
 */
private fun readReply(response: Response): Reply {
    val content =
        try {
            apiJson.decodeFromString(Content.serializer(), response.body.string())
        } catch (_: IllegalArgumentException) {
            null
        }
    val cookies = Cookie.parseAll(response.request.url, response.headers)
    return Reply(response.code, content, RefreshToken.find(cookies))
}
