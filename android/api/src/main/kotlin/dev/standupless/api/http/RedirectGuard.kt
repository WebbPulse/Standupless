package dev.standupless.api.http

import dev.standupless.api.ApiServer
import okhttp3.Interceptor
import okhttp3.Response

/**
 * Stops redirects that lead away from the API.
 *
 * It has to be a network interceptor, because those see each answer before OkHttp follows it. With
 * its `Location` removed, a redirect is not followed and reaches the caller as it is, so the other
 * server is never contacted.
 *
 * @param server the only server a redirect may lead to.
 */
internal class RedirectGuard(private val server: ApiServer) : Interceptor {
    /**
     * Passes the request on, and checks where its answer leads.
     *
     * @param chain the request and the way to send it.
     * @return the answer.
     */
    override fun intercept(chain: Interceptor.Chain): Response {
        val response = chain.proceed(chain.request())
        val location = response.header("Location") ?: return response
        val target = response.request.url.resolve(location)
        return if (target != null && server.hasSameOrigin(target)) {
            response
        } else {
            response.newBuilder().removeHeader("Location").build()
        }
    }
}
