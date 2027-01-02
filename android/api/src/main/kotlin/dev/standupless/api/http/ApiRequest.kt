package dev.standupless.api.http

/**
 * One API call, before it is signed.
 *
 * @property method the HTTP method in capitals.
 * @property path the path's segments, not yet encoded.
 * @property query the values of each query parameter, where none leaves the parameter out.
 * @property body the JSON to send, or `null` for none.
 */
internal data class ApiRequest(
    val method: String,
    val path: List<String>,
    val query: Map<String, List<String>> = emptyMap(),
    val body: String? = null,
)
