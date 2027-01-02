package dev.standupless.api.generator

private val PLACEHOLDER: Regex = Regex("""\{(\w+)\}""")

/**
 * Writes the source file with every model and choice.
 *
 * @param spec the client's contents.
 * @return the Kotlin source.
 */
internal fun renderModels(spec: ApiSpec): String = buildString {
    appendLine("package dev.standupless.api.model")
    appendLine()
    appendLine("import dev.standupless.api.Change")
    appendLine("import kotlin.time.Instant")
    appendLine("import kotlinx.serialization.DeserializationStrategy")
    appendLine("import kotlinx.serialization.SerialName")
    appendLine("import kotlinx.serialization.Serializable")
    appendLine("import kotlinx.serialization.SerializationException")
    appendLine("import kotlinx.serialization.json.JsonContentPolymorphicSerializer")
    appendLine("import kotlinx.serialization.json.JsonElement")
    appendLine("import kotlinx.serialization.json.JsonPrimitive")
    appendLine("import kotlinx.serialization.json.jsonObject")
    spec.models.forEach { model ->
        val unions = spec.unions.filter { union -> union.kinds.any { it.model == model.name } }
        appendModel(model, unions.map(Union::name))
    }
    spec.unions.forEach { union -> appendUnion(union) }
    spec.choices.forEach { choice -> appendChoice(choice) }
}

/**
 * Writes the source file with the client's interface, and what calls the API behind it.
 *
 * @param spec the client's contents.
 * @return the Kotlin source.
 */
internal fun renderClient(spec: ApiSpec): String = buildString {
    appendLine("package dev.standupless.api")
    appendLine()
    appendLine("import dev.standupless.api.http.ApiRequest")
    appendLine("import dev.standupless.api.http.ApiTransport")
    appendLine("import dev.standupless.api.http.apiJson")
    appendLine("import dev.standupless.api.model.*")
    appendLine("import kotlin.time.Instant")
    appendLine("import kotlinx.serialization.serializer")
    appendLine()
    appendLine("/**")
    appendLine(" * The Standupless API, as one signed-in session sees it.")
    appendLine(" *")
    appendLine(" * Create one per session, so that its requests share their token refreshes.")
    appendLine(" *")
    appendLine(" * Every call throws an [ApiException] when it does not get its answer, and an")
    appendLine(" * [IllegalArgumentException] when an id cannot be part of a path.")
    appendLine(" */")
    appendLine("public interface StanduplessApi {")
    spec.operations.forEach { operation -> appendDeclaration(operation) }
    appendLine("}")
    appendLine()
    appendLine("/**")
    appendLine(" * Creates a client for one session.")
    appendLine(" *")
    appendLine(" * @param server the API to call, and the only server that receives the token.")
    appendLine(" * @param sessionId the session whose tokens may be used, as in [AccessToken].")
    appendLine(" * @param tokens where access tokens come from.")
    appendLine(" * @return the client.")
    appendLine(" */")
    appendLine("public fun StanduplessApi(")
    appendLine("    server: ApiServer,")
    appendLine("    sessionId: String,")
    appendLine("    tokens: AccessTokenSource,")
    appendLine("): StanduplessApi = HttpStanduplessApi(ApiTransport(server, sessionId, tokens))")
    appendLine()
    appendLine("/** Sends each call to the API. */")
    appendLine("private class HttpStanduplessApi(")
    appendLine("    private val transport: ApiTransport,")
    appendLine(") : StanduplessApi {")
    spec.operations.forEach { operation -> appendOperation(operation) }
    appendLine("}")
}

/**
 * Writes text as a Kotlin string literal.
 *
 * @param text the text.
 * @return the literal with its quotes.
 */
internal fun quoted(text: String): String = buildString {
    append('"')
    text.forEach { character ->
        when {
            character in "\"\\$" -> append('\\').append(character)
            character < ' ' -> append("\\u").append(character.code.toString(16).padStart(4, '0'))
            else -> append(character)
        }
    }
    append('"')
}

/**
 * Adds a data class.
 *
 * @param model the class to add.
 * @param unions the interfaces it implements.
 */
private fun StringBuilder.appendModel(model: Model, unions: List<String>) {
    appendLine()
    appendDoc(model.description ?: "The API's `${model.name}`.", "")
    appendLine("@Serializable")
    appendLine("public data class ${model.name}(")
    model.properties.forEach { property ->
        appendDoc(property.description ?: "The API's `${property.jsonName}`.", "    ")
        appendLine("    @SerialName(${quoted(property.jsonName)})")
        val default = property.default?.let { expression -> " = $expression" }.orEmpty()
        appendLine("    public val ${memberName(property.jsonName)}: ${property.type}$default,")
    }
    val end = if (unions.isEmpty()) ")" else ") : ${unions.joinToString()}"
    if (model.properties.none(Property::isSecret)) {
        appendLine(end)
        return
    }
    appendLine("$end {")
    appendDoc("Describes the value without revealing the token in it.", "    ")
    appendLine("    override fun toString(): String = ${quoted("${model.name}(redacted)")}")
    appendLine("}")
}

/**
 * Adds the interface that the models of a union share, and the serializer that picks one.
 *
 * @param union the union to add.
 */
private fun StringBuilder.appendUnion(union: Union) {
    val serializer = "${union.name}Serializer"
    appendLine()
    appendDoc("One of ${union.kinds.joinToString { kind -> "[${kind.model}]" }}.", "")
    appendLine("@Serializable(with = $serializer::class)")
    appendLine("public sealed interface ${union.name}")
    appendLine()
    appendDoc("Picks the kind of [${union.name}] whose required keys are all there.", "")
    appendLine("public object $serializer :")
    appendLine("    JsonContentPolymorphicSerializer<${union.name}>(${union.name}::class) {")
    appendLine("    override fun selectDeserializer(")
    appendLine("        element: JsonElement,")
    appendLine("    ): DeserializationStrategy<${union.name}> {")
    appendLine("        val keys = element.jsonObject.keys")
    appendLine("        return when {")
    union.kinds.forEach { kind ->
        val required = kind.requiredKeys.joinToString(transform = ::quoted)
        appendLine("            keys.containsAll(listOf($required)) -> ${kind.model}.serializer()")
    }
    val message = quoted("Not a known kind of ${union.name}")
    appendLine("            else -> throw SerializationException($message)")
    appendLine("        }")
    appendLine("    }")
    appendLine("}")
}

/**
 * Adds a string type with constants for its known values.
 *
 * It is not a Kotlin enum, because an installed app must still read an answer that has a value
 * added after the app was built.
 *
 * @param choice the type to add.
 */
private fun StringBuilder.appendChoice(choice: Choice) {
    appendLine()
    appendDoc("A value the API may add to, so it can be one that has no constant here.", "")
    appendLine("@JvmInline")
    appendLine("@Serializable")
    appendLine("public value class ${choice.name}(")
    appendLine("    /** The value as the API writes it. */")
    appendLine("    public val value: String,")
    appendLine(") {")
    appendLine("    /** The values known when the app was built. */")
    appendLine("    public companion object {")
    choice.values.forEach { value ->
        appendDoc("The API's `$value`.", "        ")
        val constant = constantName(value)
        val instance = "${choice.name}(${quoted(value)})"
        appendLine("        public val $constant: ${choice.name} = $instance")
    }
    appendLine("    }")
    appendLine("}")
}

/**
 * Finds a call's path parameters.
 *
 * @param operation the call.
 * @return the parameters, in the order of the path.
 */
private fun pathParameters(operation: Operation): List<Parameter> =
    PLACEHOLDER.findAll(operation.path).map { match -> match.groupValues[1] }.toList().map { name ->
        requireNotNull(operation.parameters.find { it.inPath && it.wireName == name }) {
            "No parameter for $name in ${operation.path}"
        }
    }

/**
 * Finds a call's query parameters.
 *
 * @param operation the call.
 * @return the parameters, with the required ones first.
 */
private fun queryParameters(operation: Operation): List<Parameter> =
    operation.parameters.filterNot(Parameter::inPath).sortedByDescending { it.required }

/**
 * Adds a call to the interface.
 *
 * @param operation the call to add.
 */
private fun StringBuilder.appendDeclaration(operation: Operation) {
    appendLine()
    appendDoc(operation.description ?: "Calls `${operation.path}`.", "    ")
    appendLine("    public suspend fun ${signature(operation, " = null")}")
}

/**
 * Writes a call's name, parameters and result.
 *
 * Path parameters come first, in the order of the path, then the body, then the query.
 *
 * @param operation the call.
 * @param default what follows the type of an optional parameter.
 * @return the Kotlin source.
 */
private fun signature(operation: Operation, default: String): String = buildString {
    appendLine("${operation.name}(")
    pathParameters(operation).forEach { parameter ->
        appendLine("        ${memberName(parameter.wireName)}: ${parameter.type},")
    }
    operation.body?.let { type -> appendLine("        body: $type,") }
    queryParameters(operation).forEach { parameter ->
        val suffix = if (parameter.required) "" else "?$default"
        appendLine("        ${memberName(parameter.wireName)}: ${parameter.type}$suffix,")
    }
    append("    )${operation.result?.let { type -> ": $type" }.orEmpty()}")
}

/**
 * Adds the function that sends one call.
 *
 * @param operation the call to add.
 */
private fun StringBuilder.appendOperation(operation: Operation) {
    val path = pathParameters(operation)
    val query = queryParameters(operation)
    appendLine()
    appendLine("    override suspend fun ${signature(operation, "")} {")
    appendLine("        val request = ApiRequest(")
    appendLine("            method = ${quoted(operation.method)},")
    appendLine("            path = listOf(${pathSegments(operation.path, path)}),")
    appendLine("            query = mapOf<String, List<String>>(")
    query.forEach { appendLine("                ${quoted(it.wireName)} to ${queryValues(it)},") }
    appendLine("            ),")
    operation.body?.let { type ->
        appendLine("            body = apiJson.encodeToString(serializer<$type>(), body),")
    }
    appendLine("        )")
    val result = operation.result
    if (result == null) {
        appendLine("        transport.send(request)")
    } else {
        appendLine("        return transport.read(request, serializer<$result>())")
    }
    appendLine("    }")
}

/**
 * Writes the segments of a path as list items.
 *
 * @param path the path template.
 * @param parameters the parameters in it.
 * @return the Kotlin expressions, separated by commas.
 */
private fun pathSegments(path: String, parameters: List<Parameter>): String =
    path.removePrefix("/").split("/").joinToString { segment ->
        val name = PLACEHOLDER.matchEntire(segment)?.groupValues?.get(1)
        require(name != null || '{' !in segment) { "Path not supported: $path" }
        val parameter = parameters.find { it.wireName == name }
        if (parameter == null) {
            quoted(segment)
        } else {
            memberName(parameter.wireName) + textAccess(parameter.type, ".")
        }
    }

/**
 * Writes the expression for a query parameter's values, which is an empty list when it is not set.
 *
 * @param parameter the parameter.
 * @return the Kotlin expression.
 */
private fun queryValues(parameter: Parameter): String {
    val name = memberName(parameter.wireName)
    return when {
        parameter.itemType != null -> {
            val items = if (parameter.required) name else "$name.orEmpty()"
            "$items.map { item -> item${textAccess(parameter.itemType, ".")} }"
        }

        parameter.required -> "listOf($name${textAccess(parameter.type, ".")})"

        else -> "listOfNotNull($name${textAccess(parameter.type, "?.")})"
    }
}

/**
 * Writes what turns a single value into the text that goes in a URL.
 *
 * @param type the value's type.
 * @param access how to reach a member, `.` or `?.`.
 * @return the member access, which is empty for a string.
 */
private fun textAccess(type: String, access: String): String = when (type) {
    "String" -> ""
    "Long", "Double", "Boolean", "Instant" -> "${access}toString()"
    else -> "${access}value"
}

/**
 * Adds a documentation comment.
 *
 * @param text the text, in which anything that would open or close a comment is defused.
 * @param indent the spaces before each line.
 */
private fun StringBuilder.appendDoc(text: String, indent: String) {
    appendLine("$indent/**")
    text.trim().lines().forEach { line ->
        val safe = line.trim().replace("*/", "*&#47;").replace("/*", "/&#42;")
        appendLine("$indent * $safe".trimEnd())
    }
    appendLine("$indent */")
}
