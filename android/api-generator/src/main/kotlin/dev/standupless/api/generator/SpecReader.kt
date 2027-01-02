package dev.standupless.api.generator

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull

private const val SCHEMA_PREFIX: String = "#/components/schemas/"
private const val JSON_TYPE: String = "application/json"
private val SCALARS: Set<String> = setOf("String", "Long", "Double", "Boolean")

/**
 * Reads the allowlisted part of an OpenAPI 3.1 document.
 *
 * It knows the constructs that this API uses. Anything else is an error that names the place, so a
 * schema change that the client cannot express fails the build instead of being left out.
 *
 * Pydantic writes an optional value as `anyOf` of its type and `null`, which becomes a plain
 * nullable Kotlin type.
 *
 * @param document the whole document.
 */
internal class SpecReader(private val document: JsonObject) {
    private val schemas: JsonObject =
        document.child("components", "the document").child("schemas", "components")
    private val choices: MutableMap<String, Choice> = sortedMapOf()
    private val unions: MutableMap<String, Union> = sortedMapOf()
    private val found: MutableSet<String> = linkedSetOf()

    /** Schemas that requests send, where a required `null` must be written out. */
    private val sent: MutableSet<String> = mutableSetOf()

    /** Bodies of partial updates, where a missing key and a `null` mean different things. */
    private val patches: MutableSet<String> = mutableSetOf()

    /**
     * Reads the given operations and every schema they use.
     *
     * @param ids the operation ids to read.
     * @return the calls and their types.
     * @throws IllegalArgumentException when an operation is missing, two types would share a name,
     * or the schema uses something this reader does not know.
     */
    fun read(ids: Set<String>): ApiSpec {
        val sources = sources().filter { source -> source.id in ids }
        val missing = ids - sources.map(Source::id).toSet()
        require(missing.isEmpty()) { "Operations missing from the schema: $missing" }
        sources.forEach(::noteBody)

        val ambiguous = sources.groupingBy(Source::shortName).eachCount().filterValues { it > 1 }
        val operations =
            sources.map { source ->
                val isAmbiguous = source.shortName in ambiguous
                operation(source, if (isAmbiguous) source.id else source.shortName)
            }
        val models = models()
        val names = models.map(Model::name) + choices.keys + unions.keys
        val repeated = names.groupingBy { it }.eachCount().filterValues { it > 1 }.keys
        require(repeated.isEmpty()) { "More than one type would be named: $repeated" }
        return ApiSpec(
            models = models.sortedBy(Model::name),
            choices = choices.values.toList(),
            unions = unions.values.toList(),
            operations = operations,
        )
    }

    /**
     * Lists every operation in the document.
     *
     * @return the operations with where they were found.
     */
    private fun sources(): List<Source> =
        document.child("paths", "the document").flatMap { (path, item) ->
            item.jsonObject.mapNotNull { (method, member) ->
                val operation = member as? JsonObject ?: return@mapNotNull null
                operation.text("operationId")?.let { id -> Source(id, path, method, operation) }
            }
        }

    /**
     * Remembers what an operation's body sends, before any type is read.
     *
     * @param source the operation.
     */
    private fun noteBody(source: Source) {
        val body = bodySchema(source) ?: return
        noteSent(body)
        if (source.method == "patch") {
            body.text("\$ref")?.let { reference -> patches += schemaKey(reference) }
        }
    }

    /**
     * Remembers every schema that a request can contain.
     *
     * @param element any part of a request's schema.
     */
    private fun noteSent(element: JsonElement) {
        when (element) {
            is JsonArray -> element.forEach(::noteSent)

            is JsonObject -> {
                val key = element.text("\$ref")?.let(::schemaKey)
                if (key != null && sent.add(key)) noteSent(schemas.child(key, "schemas"))
                element.values.forEach(::noteSent)
            }

            is JsonPrimitive -> Unit
        }
    }

    /**
     * Reads one operation.
     *
     * @param source the operation.
     * @param name the API name to call it by.
     * @return the call.
     */
    private fun operation(source: Source, name: String): Operation {
        val parameters =
            source.operation["parameters"]?.jsonArray.orEmpty().map { element ->
                parameter(element.jsonObject, typeName(name), source.id)
            }
        errorSchemas(source).forEach { schema -> typeOf(schema, typeName(name) + "Error") }
        val typeName = typeName(name)
        return Operation(
            name = memberName(name),
            description = source.operation.text("description")?.let(::withoutPythonSections),
            method = source.method.uppercase(),
            path = source.path,
            parameters = parameters,
            body = bodySchema(source)?.let { schema -> typeOf(schema, typeName + "Body") },
            result = resultSchema(source)?.let { schema -> typeOf(schema, typeName + "Result") },
        )
    }

    /**
     * Reads one parameter.
     *
     * @param parameter the parameter object.
     * @param owner the operation's type name, which prefixes the types made for it.
     * @param place the operation id, for errors.
     * @return the parameter.
     */
    private fun parameter(parameter: JsonObject, owner: String, place: String): Parameter {
        val name = requireNotNull(parameter.text("name")) { "A parameter has no name: $place" }
        val location = parameter.text("in")
        require(location == "path" || location == "query") { "Not supported: $name in $place" }
        val (schema, _) = withoutNull(parameter.child("schema", "$place $name"))
        val isList = schema.text("type") == "array"
        val single = if (isList) schema.child("items", "$place $name") else schema
        val type = typeOf(single, owner + typeName(name))
        require(type in SCALARS || type in choices || type == "Instant") {
            "Not a single value: $name in $place"
        }
        return Parameter(
            wireName = name,
            inPath = location == "path",
            type = if (isList) "List<$type>" else type,
            itemType = if (isList) type else null,
            required = parameter["required"]?.jsonPrimitive?.booleanOrNull == true,
        )
    }

    /**
     * Finds the schema of an operation's JSON body.
     *
     * @param source the operation.
     * @return the schema, or `null` when it takes no body.
     */
    private fun bodySchema(source: Source): JsonObject? =
        (source.operation["requestBody"] as? JsonObject)?.let { jsonSchema(it, source.id) }

    /**
     * Finds the schema of an operation's successful answer.
     *
     * @param source the operation.
     * @return the schema, or `null` when it answers nothing.
     */
    private fun resultSchema(source: Source): JsonObject? {
        val successes =
            source.operation
                .child("responses", source.id)
                .filterKeys { status -> status.startsWith("2") }
                .values
        require(successes.size == 1) { "Expected one successful answer: ${source.id}" }
        val answer = successes.single().jsonObject
        val hasContent = (answer["content"] as? JsonObject).orEmpty().isNotEmpty()
        return if (hasContent) jsonSchema(answer, source.id) else null
    }

    /**
     * Finds the schemas of an operation's error answers.
     *
     * @param source the operation.
     * @return the schemas of the ones that have a body.
     */
    private fun errorSchemas(source: Source): List<JsonObject> = source.operation
        .child("responses", source.id)
        .filterKeys { status -> !status.startsWith("2") }
        .values
        .map(JsonElement::jsonObject)
        .filter { answer -> "content" in answer }
        .map { answer -> jsonSchema(answer, source.id) }

    /**
     * Finds the JSON schema of a body or an answer.
     *
     * @param message the body or answer object.
     * @param place the operation id, for errors.
     * @return the schema.
     */
    private fun jsonSchema(message: JsonObject, place: String): JsonObject =
        message.child("content", place).child(JSON_TYPE, place).child("schema", place)

    /**
     * Reads every schema found so far, and the ones found while doing so.
     *
     * @return the models.
     */
    private fun models(): List<Model> = buildList {
        while (size < found.size) {
            add(model(found.elementAt(size)))
        }
    }

    /**
     * Reads one object schema.
     *
     * @param key the schema's key in the document.
     * @return the model.
     */
    private fun model(key: String): Model {
        val schema = schemas.child(key, "schemas")
        val required = requiredKeys(schema)
        val properties =
            schema.child("properties", key).map { (name, element) ->
                property(key, name, element.jsonObject, name in required)
            }
        return Model(modelName(key), schema.text("description"), properties)
    }

    /**
     * Reads one property and decides what leaving it out means.
     *
     * @param key the key of the schema it belongs to.
     * @param name the property's JSON name.
     * @param schema the property's schema.
     * @param isRequired whether the schema lists it as required.
     * @return the property.
     */
    private fun property(
        key: String,
        name: String,
        schema: JsonObject,
        isRequired: Boolean,
    ): Property {
        val (bare, isNullable) = withoutNull(schema)
        val type = typeOf(bare, modelName(key) + typeName(name))
        val optional = if (isNullable) "$type?" else type
        val default = schema["default"]
        val (kotlinType, kotlinDefault) =
            when {
                isRequired && isNullable && key !in sent -> optional to "null"
                isRequired -> optional to null
                key in patches && isNullable -> "Change<$type>" to "Change.Unchanged"
                key in patches || default == null || default is JsonNull -> "$type?" to "null"
                else -> optional to literal(default, type, "$key.$name")
            }
        return Property(name, schema.text("description"), kotlinType, kotlinDefault)
    }

    /**
     * Writes a default value as Kotlin.
     *
     * @param value the default in JSON.
     * @param type the Kotlin type it must have.
     * @param place where it was found, for errors.
     * @return the Kotlin expression.
     */
    private fun literal(value: JsonElement, type: String, place: String): String {
        val primitive = value as? JsonPrimitive
        val text = primitive?.contentOrNull.orEmpty()
        return when {
            primitive == null -> null

            type in choices -> {
                require(text in choices.getValue(type).values) { "Not a value of $type: $place" }
                "$type.${constantName(text)}"
            }

            type == "String" && primitive.isString -> quoted(text)

            type == "Boolean" -> primitive.booleanOrNull?.toString()

            type == "Long" -> primitive.longOrNull?.toString()

            else -> null
        } ?: throw IllegalArgumentException("Default not supported: $value in $place")
    }

    /**
     * Finds the Kotlin type of a schema, and remembers the types it needs.
     *
     * @param schema the schema.
     * @param name the name for a type that the schema does not name itself.
     * @return the Kotlin type.
     */
    private fun typeOf(schema: JsonObject, name: String): String {
        val (bare, isNullable) = withoutNull(schema)
        val reference = bare.text("\$ref")
        val values = bare["enum"]?.jsonArray ?: bare["const"]?.let { value -> listOf(value) }
        val type =
            when {
                reference != null -> referencedType(schemaKey(reference))
                "anyOf" in bare -> union(bare, name)
                values != null -> choice(name, values)
                else -> plainType(bare, name)
            }
        return if (isNullable) "$type?" else type
    }

    /**
     * Finds the Kotlin type of a schema that another one refers to.
     *
     * @param key the schema's key in the document.
     * @return the Kotlin type.
     */
    private fun referencedType(key: String): String {
        val schema = schemas.child(key, "schemas")
        if ("properties" !in schema) return typeOf(schema, modelName(key))
        found += key
        return modelName(key)
    }

    /**
     * Finds the Kotlin type of a schema that only has a `type`.
     *
     * @param schema the schema.
     * @param name the name for a type inside it that the schema does not name itself.
     * @return the Kotlin type.
     */
    private fun plainType(schema: JsonObject, name: String): String =
        when (val type = schema.text("type")) {
            "string" -> if (schema.text("format") == "date-time") "Instant" else "String"

            "integer" -> "Long"

            "number" -> "Double"

            "boolean" -> "Boolean"

            "array" -> "List<${typeOf(schema.child("items", name), name)}>"

            "object" -> {
                require("properties" !in schema) { "Inline object not supported: $name" }
                val values = schema["additionalProperties"]
                val value = if (values is JsonObject) typeOf(values, name) else "JsonElement"
                "Map<String, $value>"
            }

            else -> throw IllegalArgumentException("Type not supported: $type in $name")
        }

    /**
     * Finds the Kotlin type of a value that can be one of several types.
     *
     * @param schema the schema with its alternatives.
     * @param name the name for the type the alternatives share.
     * @return `JsonPrimitive` for plain values, or an interface for objects.
     */
    private fun union(schema: JsonObject, name: String): String {
        val options = schema.getValue("anyOf").jsonArray.map(JsonElement::jsonObject)
        val types = options.map { option -> typeOf(option, name) }
        if (types.all(SCALARS::contains)) return "JsonPrimitive"
        val keys = options.mapNotNull { option -> option.text("\$ref")?.let(::schemaKey) }
        val areObjects = keys.size == options.size && keys.all(found::contains)
        require(areObjects && keys.none(sent::contains)) { "Union not supported: $types in $name" }
        unions[name] = objectUnion(keys.map { key -> schemas.child(key, "schemas") to key }, name)
        return name
    }

    /**
     * Works out how to tell the models of a union apart.
     *
     * A model is recognized by the keys it requires, so each one needs a required key that the
     * models tried after it do not have.
     *
     * @param models the schemas with their keys in the document.
     * @param name the union's name.
     * @return the union.
     */
    private fun objectUnion(models: List<Pair<JsonObject, String>>, name: String): Union {
        val ordered = models.sortedByDescending { (schema, _) -> requiredKeys(schema).size }
        ordered.forEachIndexed { index, (schema, key) ->
            ordered.drop(index + 1).forEach { (other, _) ->
                val own = requiredKeys(schema) - other.child("properties", name).keys
                require(own.isNotEmpty()) { "Cannot tell $key apart in $name" }
            }
        }
        val kinds =
            ordered.map { (schema, key) -> UnionKind(modelName(key), requiredKeys(schema)) }
        return Union(name, kinds)
    }

    /**
     * Lists the keys an object always has.
     *
     * @param schema the object's schema.
     * @return the keys.
     */
    private fun requiredKeys(schema: JsonObject): Set<String> = schema["required"]
        ?.jsonArray
        .orEmpty()
        .map { name -> name.jsonPrimitive.content }
        .toSet()

    /**
     * Remembers a string with known values.
     *
     * @param name the name for its type.
     * @param values the values in JSON.
     * @return the type name.
     */
    private fun choice(name: String, values: List<JsonElement>): String {
        val texts =
            values.map { value ->
                require(value is JsonPrimitive && value.isString) { "Not text: $value in $name" }
                value.content
            }
        require(texts.distinctBy(::constantName).size == texts.size) {
            "Two values share a constant name: $texts in $name"
        }
        val choice = Choice(name, texts)
        val known = choices.getOrPut(name) { choice }
        require(known == choice) { "More than one type would be named: $name" }
        return name
    }

    /**
     * Removes `null` from a schema's alternatives.
     *
     * @param schema the schema.
     * @return the schema without `null`, and whether `null` was there.
     */
    private fun withoutNull(schema: JsonObject): Pair<JsonObject, Boolean> {
        val alternatives = schema["anyOf"]?.jsonArray ?: return schema to false
        val remaining = alternatives.filter { option -> option.jsonObject.text("type") != "null" }
        val isNullable = remaining.size < alternatives.size
        return when {
            remaining.size == 1 -> remaining.single().jsonObject to isNullable
            else -> JsonObject(schema + ("anyOf" to JsonArray(remaining))) to isNullable
        }
    }

    /**
     * Finds the schema that a reference points to.
     *
     * @param reference the reference.
     * @return the schema's key in the document.
     */
    private fun schemaKey(reference: String): String {
        require(reference.startsWith(SCHEMA_PREFIX)) { "Reference not supported: $reference" }
        return reference.removePrefix(SCHEMA_PREFIX)
    }

    /**
     * An operation as it stands in the document.
     *
     * @property id the operation id.
     * @property path the path template.
     * @property method the HTTP method in lowercase.
     * @property operation the operation object.
     */
    private data class Source(
        val id: String,
        val path: String,
        val method: String,
        val operation: JsonObject,
    ) {
        /** The short name inside the operation id. */
        val shortName: String = operationName(id, path, method)
    }
}

/**
 * Cuts a Python docstring's sections off a description, because they name Python arguments.
 *
 * @param description the description.
 * @return the text before the first section.
 */
private fun withoutPythonSections(description: String): String =
    description.substringBefore("\n\nArgs:").substringBefore("\n\nReturns:")

/**
 * Reads a string member.
 *
 * @param key the member's key.
 * @return the string, or `null` when the member is missing or something else.
 */
private fun JsonObject.text(key: String): String? =
    (this[key] as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content

/**
 * Reads an object member that has to be there.
 *
 * @param key the member's key.
 * @param place where this object was found, for errors.
 * @return the member.
 * @throws IllegalArgumentException when it is missing or not an object.
 */
private fun JsonObject.child(key: String, place: String): JsonObject =
    requireNotNull(this[key] as? JsonObject) { "Expected an object at $key in $place" }
