package dev.standupless.api.generator

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for the Kotlin text, whose real proof is that the API module compiles it. */
class RenderingTest {
    /** A property keeps its JSON name, type and default. */
    @Test
    fun writesProperties() {
        val property = Property("assignee_id", null, "Change<String>", "Change.Unchanged")
        val source = renderModels(spec(models = listOf(Model("Update", null, listOf(property)))))
        assertTrue(source.contains("""@SerialName("assignee_id")"""))
        assertTrue(source.contains("public val assigneeId: Change<String> = Change.Unchanged,"))
    }

    /** A model with a token in it does not show it when it is logged. */
    @Test
    fun hidesTokens() {
        val models =
            listOf("token", "device_token", "title").map { name ->
                Model("Has_$name", null, listOf(Property(name, null, "String", null)))
            }
        val source = renderModels(spec(models = models))
        assertTrue(source.contains("""toString(): String = "Has_token(redacted)""""))
        assertTrue(source.contains("""toString(): String = "Has_device_token(redacted)""""))
        assertFalse(source.contains("Has_title(redacted)"))
    }

    /** Text from the schema cannot end the comment it is put in. */
    @Test
    fun keepsDescriptionsInsideTheirComment() {
        val source = renderModels(spec(models = listOf(Model("A", "x */ class B /* y", listOf()))))
        assertFalse(source.contains("*/ class B"))
    }

    /** Path values, lists and optional values each reach the request. */
    @Test
    fun writesCalls() {
        val operation =
            Operation(
                name = "listIssues",
                description = null,
                method = "GET",
                path = "/api/{team_id}/issues",
                parameters =
                    listOf(
                        Parameter("state", false, "List<State>", "State", false),
                        Parameter("limit", false, "Long", null, false),
                        Parameter("team_id", true, "String", null, true),
                    ),
                body = null,
                result = "IssueList",
            )
        val source = renderClient(spec(operations = listOf(operation)))
        assertTrue(source.contains("""path = listOf("api", teamId, "issues"),"""))
        assertTrue(source.contains(""""state" to state.orEmpty().map { item -> item.value },"""))
        assertTrue(source.contains(""""limit" to listOfNotNull(limit?.toString()),"""))
        assertTrue(source.contains("return transport.read(request, serializer<IssueList>())"))
    }

    /** Names follow Kotlin's rules, including its reserved words. */
    @Test
    fun writesKotlinNames() {
        assertEquals("`object`", memberName("object"))
        assertEquals("IN_PROGRESS", constantName("in-progress"))
        assertEquals("_2FA", constantName("2fa"))
        assertEquals("IssueRead", modelName("app__api__schemas__IssueRead"))
    }

    /**
     * Creates the contents of a client.
     *
     * @param models its models.
     * @param operations its calls.
     * @return the contents.
     */
    private fun spec(
        models: List<Model> = emptyList(),
        operations: List<Operation> = emptyList(),
    ): ApiSpec = ApiSpec(models, emptyList(), emptyList(), operations)
}
