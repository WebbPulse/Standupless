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

    /** A model with a credential in it does not show it when it is logged. */
    @Test
    fun hidesCredentials() {
        val secrets =
            listOf("token", "api_token", "secret", "oidc_client_secret", "api_key", "linear_key")
        val others = listOf("title", "issue_key", "token_hint")
        val models =
            (secrets + others).map { name ->
                Model("Has_$name", null, listOf(Property(name, null, "String", null)))
            }
        val source = renderModels(spec(models = models))
        val hidden = (secrets + others).filter { name -> "Has_$name(redacted)" in source }
        assertEquals(secrets, hidden)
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

        val parameters = "        teamId: String,\n        state: List<State>?%s,\n"
        val declared = "    public suspend fun listIssues(\n${parameters.format(" = null")}"
        val sent = "    override suspend fun listIssues(\n${parameters.format("")}"
        assertTrue(source.contains(declared))
        assertTrue(source.contains(sent))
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
