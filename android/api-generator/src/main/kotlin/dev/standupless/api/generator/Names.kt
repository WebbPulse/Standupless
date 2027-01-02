package dev.standupless.api.generator

private val SEPARATORS: Regex = Regex("[^A-Za-z0-9]+")

private val KEYWORDS: Set<String> =
    setOf(
        "as", "break", "class", "continue", "do", "else", "false", "for", "fun", "if", "in",
        "interface", "is", "null", "object", "package", "return", "super", "this", "throw",
        "true", "try", "typealias", "typeof", "val", "var", "when", "while",
    )

/**
 * Turns an API name into a Kotlin type name, such as `assignee_id` into `AssigneeId`.
 *
 * @param name the API name.
 * @return the type name.
 */
internal fun typeName(name: String): String =
    name.split(SEPARATORS).joinToString("") { word -> word.replaceFirstChar(Char::uppercaseChar) }

/**
 * Turns an API name into a Kotlin property or function name, such as `assignee_id` into
 * `assigneeId`.
 *
 * @param name the API name.
 * @return the name, in backticks when it is a Kotlin keyword.
 */
internal fun memberName(name: String): String {
    val member = typeName(name).replaceFirstChar(Char::lowercaseChar)
    return if (member in KEYWORDS) "`$member`" else member
}

/**
 * Turns one value of a choice into a Kotlin constant name, such as `in_progress` into
 * `IN_PROGRESS`.
 *
 * @param value the value.
 * @return the constant name.
 * @throws IllegalArgumentException when the value has nothing to make a name from.
 */
internal fun constantName(value: String): String {
    val constant = value.split(SEPARATORS).filter(String::isNotEmpty).joinToString("_").uppercase()
    require(constant.isNotEmpty()) { "No constant name for the value: $value" }
    return if (constant.first().isDigit()) "_$constant" else constant
}

/**
 * Finds the class name for a schema, which FastAPI may have prefixed with its Python module.
 *
 * @param schema the schema's key in the document.
 * @return the class name.
 */
internal fun modelName(schema: String): String = typeName(schema.substringAfterLast("__"))

/**
 * Finds the short name inside an operation id, which FastAPI builds from the Python function, the
 * path and the method.
 *
 * @param id the operation id.
 * @param path the path template.
 * @param method the HTTP method in lowercase.
 * @return the Python function's name, or the whole id when it was not built that way.
 */
internal fun operationName(id: String, path: String, method: String): String =
    id.removeSuffix("${path.replace(Regex("\\W"), "_")}_$method").ifEmpty { id }
