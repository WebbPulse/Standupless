package dev.standupless.api.generator

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for turning a schema into Kotlin types. */
class SpecReaderTest {
    /**
     * Reads a schema with one route, which answers a `User` and can patch it with the same shape.
     *
     * @param user the members of the `User` schema, in JSON.
     * @param method the route's method.
     * @param schemas more schemas, in JSON, each with a comma before it.
     * @param ids the operations to read.
     * @return the calls and types.
     */
    private fun read(
        user: String,
        method: String = "get",
        schemas: String = "",
        ids: Set<String> = setOf("user_api_users__id__$method"),
    ): ApiSpec {
        val content = """"content":{"application/json":{"schema":{"${'$'}ref":"$USER"}}}"""
        val body = if (method == "get") "" else """"requestBody":{$content},"""
        val document =
            """
            {"paths":{"/api/users/{id}":{"$method":{"operationId":"user_api_users__id__$method",
            "parameters":[{"name":"id","in":"path","required":true,"schema":{"type":"string"}}],
            $body"responses":{"200":{$content}}}}},
            "components":{"schemas":{"app__users__User":{"type":"object",$user}$schemas}}}
            """
        return SpecReader(Json.parseToJsonElement(document).jsonObject).read(ids)
    }

    /**
     * Reads a `User` with one property.
     *
     * @param schema the property's schema, in JSON.
     * @param method the route's method.
     * @param isRequired whether the property is required.
     * @return the property's Kotlin type and default.
     */
    private fun property(
        schema: String,
        method: String = "get",
        isRequired: Boolean = false,
    ): Pair<String, String?> {
        val required = if (isRequired) ""","required":["home_town"]""" else ""
        val spec = read(""""properties":{"home_town":$schema}$required""", method)
        val property = spec.models.single().properties.single()
        return property.type to property.default
    }

    /** `anyOf` with `null` is a plain nullable type, whether or not the key is required. */
    @Test
    fun readsNullableValues() {
        assertEquals("String?" to "null", property(NULLABLE_TEXT))
        assertEquals("String?" to "null", property(NULLABLE_TEXT, isRequired = true))
    }

    /** A required `null` in a request has to be given, so that it is sent. */
    @Test
    fun requiresNullableValuesThatRequestsMustSend() {
        assertEquals("String?" to null, property(NULLABLE_TEXT, "post", isRequired = true))
    }

    /** A partial update tells clearing a field from not mentioning it. */
    @Test
    fun readsPartialUpdatesAsChanges() {
        assertEquals("Change<String>" to "Change.Unchanged", property(NULLABLE_TEXT, "patch"))
        assertEquals("String?" to "null", property("""{"type":"string"}""", "patch"))
    }

    /** Plain types, lists, maps and defaults. */
    @Test
    fun readsPlainTypes() {
        assertEquals("Long" to null, property("""{"type":"integer"}""", isRequired = true))
        assertEquals("Boolean" to "false", property("""{"type":"boolean","default":false}"""))
        assertEquals(
            "String" to "\"a\\\$b\"",
            property("""{"type":"string","default":"a${'$'}b"}"""),
        )
        assertEquals(
            "Instant" to null,
            property("""{"type":"string","format":"date-time"}""", isRequired = true),
        )
        assertEquals(
            "List<Map<String, Long>>" to null,
            property(
                """
                {"type":"array","items":
                {"type":"object","additionalProperties":{"type":"integer"}}}
                """,
                isRequired = true,
            ),
        )
        assertEquals(
            "JsonPrimitive" to null,
            property("""{"anyOf":[{"type":"string"},{"type":"boolean"}]}""", isRequired = true),
        )
    }

    /** Strings with known values get a type of their own. */
    @Test
    fun readsChoices() {
        val role = """{"enum":["team_lead","guest"],"default":"guest"}"""
        val spec = read(""""properties":{"role":$role}""")
        assertEquals(listOf(Choice("UserRole", listOf("team_lead", "guest"))), spec.choices)
        assertEquals("UserRole.GUEST", spec.models.single().properties.single().default)
    }

    /** Objects that replace each other are told apart by their required keys. */
    @Test
    fun readsUnionsOfObjects() {
        val spec =
            read(
                """"properties":{"home":$PLACE_OR_CITY}""",
                schemas =
                    ""","Place":{"properties":{"name":{"type":"string"}},"required":["name"]},
                    "City":{"properties":{"name":{"type":"string"},"mayor":{"type":"string"}},
                    "required":["name","mayor"]}""",
            )
        val kinds =
            listOf(UnionKind("City", setOf("name", "mayor")), UnionKind("Place", setOf("name")))
        assertEquals(listOf(Union("UserHome", kinds)), spec.unions)
    }

    /** Objects that look the same cannot be told apart, so they fail the build. */
    @Test
    fun rejectsUnionsItCannotTellApart() {
        assertThrows(IllegalArgumentException::class.java) {
            read(
                """"properties":{"home":$PLACE_OR_CITY}""",
                schemas =
                    ""","Place":{"properties":{"name":{"type":"string"}},"required":["name"]},
                    "City":{"properties":{"name":{"type":"string"}},"required":["name"]}""",
            )
        }
    }

    /** A call is named after its Python function. */
    @Test
    fun readsTheOperation() {
        val operation = read(""""properties":{}""").operations.single()
        assertEquals("user", operation.name)
        assertEquals("GET", operation.method)
        assertEquals("User", operation.result)
        assertEquals(listOf(Parameter("id", true, "String", null, true)), operation.parameters)
    }

    /** A listed operation that the backend no longer has fails the build. */
    @Test
    fun rejectsAMissingOperation() {
        val failure =
            assertThrows(IllegalArgumentException::class.java) {
                read(""""properties":{}""", ids = setOf("removed_get"))
            }
        assertTrue(failure.message.orEmpty().contains("removed_get"))
    }

    /** A construct without a Kotlin form fails the build instead of being left out. */
    @Test
    fun rejectsWhatItDoesNotKnow() {
        listOf("""{"oneOf":[]}""", """{"type":"object","properties":{}}""", """{"enum":[1]}""")
            .forEach { schema ->
                assertThrows(schema, IllegalArgumentException::class.java) { property(schema) }
            }
    }

    private companion object {
        /** Where the `User` schema is. */
        const val USER: String = "#/components/schemas/app__users__User"

        /** A value that is one of two objects. */
        const val PLACE_OR_CITY: String =
            """{"anyOf":[{"${'$'}ref":"#/components/schemas/Place"},""" +
                """{"${'$'}ref":"#/components/schemas/City"}]}"""

        /** Optional text as Pydantic writes it. */
        const val NULLABLE_TEXT: String = """{"anyOf":[{"type":"string"},{"type":"null"}]}"""
    }
}
