package dev.standupless.api.http

import dev.standupless.api.ApiServer
import okhttp3.Interceptor
import okhttp3.Response

/**
 * Adds the environment's extra cookies to requests for the API, next to their own.
 *
 * @param server the only server that gets them.
 */
internal class ExtraCookieSender(private val server: ApiServer) : Interceptor {
    /**
     * Passes the request on with the cookies.
     *
     * @param chain the request and the way to send it.
     * @return the answer.
     */
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        if (!server.hasSameOrigin(request.url)) return chain.proceed(request)
        val extra = server.cookies.headerFor(request.url.host)
        if (extra == null) return chain.proceed(request)
        val cookies = listOfNotNull(request.header("Cookie"), extra).joinToString("; ")
        return chain.proceed(request.newBuilder().header("Cookie", cookies).build())
    }
}
