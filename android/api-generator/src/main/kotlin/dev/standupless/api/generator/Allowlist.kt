package dev.standupless.api.generator

private val TOP_LEVEL_KEY: Regex = Regex("""(\w+):.*""")
private val FILTER_KEY: Regex = Regex(""" {2}(\w+):\s*""")
private val OPERATION: Regex = Regex(""" {4}- (\w+)\s*""")

/**
 * Reads the operations to generate from the Swift generator's configuration file.
 *
 * That file is the only list, so both apps cover the same calls. Anything in its filter that this
 * reader does not know is an error, because skipping it would make the two clients differ.
 *
 * @param configuration the text of `openapi-generator-config.yaml`.
 * @return the operation ids.
 * @throws IllegalArgumentException when the filter is missing, empty or not a list of operations.
 */
internal fun readAllowlist(configuration: String): Set<String> {
    val filter =
        configuration
            .lines()
            .dropWhile { line -> line.trimEnd() != "filter:" }
            .drop(1)
            .takeWhile { line -> !TOP_LEVEL_KEY.matches(line) }
            .filter { line -> line.isNotBlank() && !line.trimStart().startsWith("#") }
    require(filter.isNotEmpty()) { "The allowlist has no filter" }
    require(FILTER_KEY.matchEntire(filter.first())?.groupValues?.get(1) == "operations") {
        "The allowlist's filter must start with operations: ${filter.first()}"
    }
    val operations =
        filter.drop(1).map { line ->
            requireNotNull(OPERATION.matchEntire(line)) { "Not an operation id: $line" }
                .groupValues[1]
        }
    require(operations.isNotEmpty()) { "The allowlist names no operations" }
    return operations.toSet()
}
