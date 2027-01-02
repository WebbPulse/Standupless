package dev.standupless.api.http

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.json.Json

/**
 * How the client reads and writes JSON.
 *
 * Unknown keys are skipped, because the API adds fields while older apps are still installed.
 * Errors leave the answer's contents out, because they are private.
 */
@OptIn(ExperimentalSerializationApi::class)
internal val apiJson: Json =
    Json {
        ignoreUnknownKeys = true
        exceptionsWithDebugInfo = false
    }
