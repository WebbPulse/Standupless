package dev.standupless.api.generator

private val SECRET_NAME: Regex = Regex("(.+_)?(token|secret|api_key)|linear_key")

/**
 * Everything the client needs, in Kotlin's terms.
 *
 * @property models the classes that requests and responses are made of.
 * @property choices the strings that have a known set of values.
 * @property unions the answers that can be one of several models.
 * @property operations the calls.
 */
internal data class ApiSpec(
    val models: List<Model>,
    val choices: List<Choice>,
    val unions: List<Union>,
    val operations: List<Operation>,
)

/**
 * A JSON object with known properties.
 *
 * @property name the class name.
 * @property description what the schema says about it, if anything.
 * @property properties its properties, in the schema's order.
 */
internal data class Model(
    val name: String,
    val description: String?,
    val properties: List<Property>,
)

/**
 * One property of a [Model].
 *
 * @property jsonName the key in JSON.
 * @property description what the schema says about it, if anything.
 * @property type the Kotlin type, with its `?` when it is nullable.
 * @property default the Kotlin expression for its default, or `null` when callers must give it.
 */
internal data class Property(
    val jsonName: String,
    val description: String?,
    val type: String,
    val default: String?,
) {
    /** Whether its name is one for a credential, which must not show up in a log. */
    val isSecret: Boolean
        get() = SECRET_NAME.matches(jsonName)
}

/**
 * A string with a known set of values, to which the server may add.
 *
 * @property name the class name.
 * @property values the values known now.
 */
internal data class Choice(val name: String, val values: List<String>)

/**
 * An answer that can be one of several models.
 *
 * @property name the interface that the models share.
 * @property kinds the models, in the order to try them.
 */
internal data class Union(val name: String, val kinds: List<UnionKind>)

/**
 * One of the models in a [Union].
 *
 * @property model the class name.
 * @property requiredKeys the JSON keys it always has, which tell it apart.
 */
internal data class UnionKind(val model: String, val requiredKeys: Set<String>)

/**
 * One API call.
 *
 * @property name the function name.
 * @property description what the schema says about it, if anything.
 * @property method the HTTP method in capitals.
 * @property path the path template, such as `/api/workspaces/{workspace_id}`.
 * @property parameters its path and query parameters.
 * @property body the type of its JSON body, or `null` when it takes none.
 * @property result the type of its JSON answer, or `null` when it answers nothing.
 */
internal data class Operation(
    val name: String,
    val description: String?,
    val method: String,
    val path: String,
    val parameters: List<Parameter>,
    val body: String?,
    val result: String?,
)

/**
 * A path or query parameter.
 *
 * @property wireName the name in the path template or the query.
 * @property inPath whether it is part of the path.
 * @property type the Kotlin type, without `?`.
 * @property itemType the type of one item when it is a list, or `null` when it is a single value.
 * @property required whether callers must give it.
 */
internal data class Parameter(
    val wireName: String,
    val inPath: Boolean,
    val type: String,
    val itemType: String?,
    val required: Boolean,
)
