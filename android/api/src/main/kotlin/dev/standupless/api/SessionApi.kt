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

private val REDEEM_TIMEOUT: Duration = 30.seconds
private val SIGN_OUT_TIMEOUT: Duration = 30.seconds

/**
 * The error codes with which the server says that a session is over.
 *
 * Any other 401, such as one from a gateway or one about an old build, is not about the session.
 */
private val ENDED_CODES: Set<String> =
    setOf("NO_SESSION", "ACCOUNT_DELETED", "ACCOUNT_DISABLED", "ACCOUNT_IS_AGENT")

/**
 * Calls the sign-in service's routes that start a session, keep it going and end it.
 *
 * Those routes are not in the API schema, so the generated client does not have them. They never
 * follow a redirect or repeat a request by themselves, because each request carries a secret that
 * the server takes only once.
 *
 * @param server the server to call, and the only one that receives those secrets.
 */
public class SessionApi(private val server: ApiServer) : SessionService {
    private val client: OkHttpClient =
        httpClient(server)
            .newBuilder()
            .followRedirects(false)
            .retryOnConnectionFailure(false)
            .build()

    override suspend fun redeem(handoff: Handoff): SignInTokens {
        val url = address("desktop-handoff/exchange").build()
        val exchange = Exchange(handoff.code, handoff.verifier, handoff.scheme)
        val json = apiJson.encodeToString(Exchange.serializer(), exchange)
        val reply =
            try {
                call(request(url, json).build(), REDEEM_TIMEOUT).answer(::readReply)
            } catch (error: ApiException.Connection) {
                throw HandoffException.NoAnswer(error.cause?.javaClass?.name.orEmpty())
            }
        return reply.toTokens()
    }

    override suspend fun refresh(token: RefreshToken, timeout: Duration): RefreshAnswer {
        val url = address("refresh").addQueryParameter("v", "2").build()
        val reply =
            try {
                call(signed(url, token), timeout).answer(::readReply)
            } catch (error: ApiException.Connection) {
                throw RefreshException.NoAnswer(error.cause?.javaClass?.name.orEmpty())
            }
        return reply.toAnswer()
    }

    override suspend fun signOut(token: RefreshToken): Boolean = try {
        val call = call(signed(address("logout").build(), token), SIGN_OUT_TIMEOUT)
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
     * Starts a request that is sent only once.
     *
     * @param url where to send it.
     * @param json its body.
     * @return the request, to add to.
     */
    private fun request(url: HttpUrl, json: String): Request.Builder = Request.Builder()
        .url(url)
        .header("Accept", "application/json")
        .post(JsonBody(json, isSentOnce = true))

    /**
     * Makes a request that carries the refresh token.
     *
     * @param url where to send it.
     * @param token the refresh token to send.
     * @return the request.
     */
    private fun signed(url: HttpUrl, token: RefreshToken): Request =
        request(url, "").header("Cookie", token.cookie).build()

    /**
     * Prepares a call.
     *
     * @param request what to send.
     * @param timeout how long to wait for the whole answer.
     * @return the call, which is not sent yet.
     */
    private fun call(request: Request, timeout: Duration): Call {
        val limit = timeout.toJavaDuration()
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
     * Works out what came of a sign-in.
     *
     * @return the new session's tokens.
     * @throws HandoffException when there are none.
     */
    fun toTokens(): SignInTokens {
        if (status == 400) throw HandoffException.CodeRefused()
        if (status != 200) throw HandoffException.Refused(status)
        val accessToken = content?.accessToken
        if (accessToken.isNullOrEmpty() || refreshToken == null) {
            throw HandoffException.UnusableAnswer()
        }
        return SignInTokens(accessToken, refreshToken)
    }

    /**
     * Takes the tokens out of a successful refresh.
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
 * The body that redeems a code.
 *
 * @property code the code.
 * @property verifier the secret behind the challenge.
 * @property scheme the custom scheme that the code came back on.
 */
@Serializable
private class Exchange(
    val code: String,
    @SerialName("code_verifier") val verifier: String,
    val scheme: String,
)

/**
 * The body of an answer.
 *
 * @property accessToken the new access token, when there is one.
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
