package dev.standupless.api.http

import okhttp3.MediaType
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody
import okio.BufferedSink

private val JSON_MEDIA_TYPE: MediaType = "application/json".toMediaType()

/**
 * A JSON request body.
 *
 * @param json the JSON text.
 * @param isSentOnce whether OkHttp must not send it again by itself. After a broken connection
 * nobody knows whether the API got the request, and sending a create twice would make two.
 */
internal class JsonBody(json: String, private val isSentOnce: Boolean) : RequestBody() {
    private val bytes: ByteArray = json.encodeToByteArray()

    /**
     * Names the body's format.
     *
     * @return the JSON media type.
     */
    override fun contentType(): MediaType = JSON_MEDIA_TYPE

    /**
     * Measures the body.
     *
     * @return its size in bytes.
     */
    override fun contentLength(): Long = bytes.size.toLong()

    /**
     * Tells OkHttp whether it may send the body again by itself.
     *
     * @return true when it may not.
     */
    override fun isOneShot(): Boolean = isSentOnce

    /**
     * Writes the body.
     *
     * @param sink where to write it.
     */
    override fun writeTo(sink: BufferedSink) {
        sink.write(bytes)
    }
}
