package dev.standupless.api.generator

import java.nio.file.Path
import kotlin.io.path.Path
import kotlin.io.path.createDirectories
import kotlin.io.path.readText
import kotlin.io.path.writeText
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject

/**
 * Writes the Kotlin API client.
 *
 * @param arguments the OpenAPI schema, the file with the operation allowlist, and the directory to
 * write the sources to.
 */
fun main(arguments: Array<String>) {
    require(arguments.size == 3) { "Usage: <schema> <allowlist> <output directory>" }
    val (schema: Path, allowlist: Path, output: Path) = arguments.map { Path(it) }
    val document = Json.parseToJsonElement(schema.readText()).jsonObject
    val spec = SpecReader(document).read(readAllowlist(allowlist.readText()))
    val models = output.resolve("dev/standupless/api/model").createDirectories()
    models.resolve("Models.kt").writeText(renderModels(spec))
    models.resolveSibling("StanduplessApi.kt").writeText(renderClient(spec))
}
