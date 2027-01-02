package dev.standupless.api

import dev.standupless.api.http.apiJson
import dev.standupless.api.model.CommentCreate
import dev.standupless.api.model.IssueCreate
import dev.standupless.api.model.IssueUpdate
import dev.standupless.api.model.PushDeviceWrite
import dev.standupless.api.model.PushDeviceWritePlatform
import dev.standupless.api.model.ReactionWrite
import dev.standupless.api.model.ReactionWriteTargetKind
import dev.standupless.api.model.SharedTeamConfigListRead
import dev.standupless.api.model.TeamConfigListRead
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.SerializationException
import kotlinx.serialization.builtins.serializer
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** Tests for the generated calls, with one in each part of the API. */
class StanduplessApiTest {
    private val server: MockWebServer = MockWebServer()
    private val api: StanduplessApi by lazy {
        StanduplessApi(ApiServer(server.url("/")), SESSION_ID, StubTokens(ownToken("token")))
    }

    /** Starts the API. */
    @Before
    fun startServer() {
        server.start()
    }

    /** Stops the API. */
    @After
    fun stopServer() {
        server.close()
    }

    /**
     * Makes one call and checks the request it sent.
     *
     * @param T the type of the answer.
     * @param expected the method and target the call should use.
     * @param answer the JSON to answer with.
     * @param status the status to answer with.
     * @param call makes the call.
     * @return the answer and the request.
     */
    private fun <T> exchange(
        expected: String,
        answer: String,
        status: Int = 200,
        call: suspend StanduplessApi.() -> T,
    ): Pair<T, RecordedRequest> {
        server.enqueue(MockResponse(code = status, body = answer))
        val result = runBlocking { api.call() }
        val request = server.takeRequest()
        assertEquals(expected, "${request.method} ${request.target}")
        return result to request
    }

    /** The signed-in person. */
    @Test
    fun readsTheCurrentUser() {
        val (user) =
            exchange(
                "GET /api/users/me",
                """
                {"id":"u1","display_name":"Ada","email":"ada@example.com","email_verified":true,
                "email_notifications":true,"notification_preferences":{},"added_later":1}
                """,
            ) { readCurrentUser() }
        assertEquals("Ada", user.displayName)
    }

    /** Issues with values that are set, `null` and missing, and the page's query. */
    @Test
    fun listsIssues() {
        val (page) =
            exchange(
                "GET /api/workspaces/w1/issues" +
                    "?team_id=t1&assignee_id=u1&assignee_id=u2&cursor=c1",
                """{"issues":[$ISSUE],"next_cursor":"c2","synced_at":"$TIMESTAMP"}""",
            ) {
                listIssues("w1", teamId = "t1", assigneeId = listOf("u1", "u2"), cursor = "c1")
            }
        val issue = page.issues.single()
        assertEquals("u2", issue.assigneeId)
        assertNull(issue.dueDate)
        assertEquals(1_796_797_283, issue.createdAt.epochSeconds)
        assertEquals(945_877_000, issue.createdAt.nanosecondsOfSecond)
        assertEquals("c2", page.nextCursor)
    }

    /** A new issue sends only what was given. */
    @Test
    fun createsAnIssue() {
        val (issue, request) =
            exchange("POST /api/workspaces/w1/issues", ISSUE, status = 201) {
                createIssue("w1", IssueCreate(teamId = "t1", title = "Generate the client"))
            }
        assertEquals("STUP-805", issue.key)
        assertEquals(
            apiJson.parseToJsonElement("""{"team_id":"t1","title":"Generate the client"}"""),
            apiJson.parseToJsonElement(request.body?.utf8().orEmpty()),
        )
        assertEquals("application/json", request.headers["Content-Type"])
    }

    /**
     * Updates an issue and reads what was sent.
     *
     * @param update the changes.
     * @return the request's body.
     */
    private fun sentUpdate(update: IssueUpdate): String? =
        exchange("PATCH /api/workspaces/w1/issues/i1", ISSUE) { updateIssue("w1", "i1", update) }
            .second
            .body
            ?.utf8()

    /** Clearing the assignee has to send an explicit `null`. */
    @Test
    fun clearsAFieldWithNull() {
        assertEquals(
            """{"assignee_id":null}""",
            sentUpdate(IssueUpdate(assigneeId = Change.Clear)),
        )
    }

    /** A field that is not mentioned has no key, so the API leaves it alone. */
    @Test
    fun leavesUnmentionedFieldsOut() {
        assertEquals("{}", sentUpdate(IssueUpdate()))
        assertEquals(
            """{"title":"Renamed"}""",
            sentUpdate(IssueUpdate(title = Change.Set("Renamed"))),
        )
    }

    /** Writing a change that should have been left out is a mistake, not a `null`. */
    @Test
    fun neverWritesAnUnchangedField() {
        val serializer = ChangeSerializer(String.serializer())
        assertThrows(SerializationException::class.java) {
            apiJson.encodeToString(serializer, Change.Unchanged)
        }
        assertEquals(Change.Clear, apiJson.decodeFromString(serializer, "null"))
        assertEquals(Change.Set("a"), apiJson.decodeFromString(serializer, "\"a\""))
    }

    /** A comment on an issue. */
    @Test
    fun addsAComment() {
        val (comment) =
            exchange(
                "POST /api/workspaces/w1/issues/i1/comments",
                """
                {"comment_id":"c1","body":"Done","author_id":"u1","author":{"user_id":"u1"},
                "issue_id":"i1","team_id":"t1","workspace_id":"w1","created_at":"$TIMESTAMP"}
                """,
                status = 201,
            ) { createComment("w1", "i1", CommentCreate(body = "Done")) }
        assertEquals("Done", comment.body)
    }

    /** A reaction on a comment. */
    @Test
    fun addsAReaction() {
        val reaction =
            ReactionWrite(
                targetId = "c1",
                targetKind = ReactionWriteTargetKind.COMMENT,
                emoji = "👍",
            )
        val (group) =
            exchange("PUT /api/workspaces/w1/reactions", """{"emoji":"👍","count":1}""") {
                addReaction("w1", reaction)
            }
        assertEquals(1, group.count)
    }

    /** A route that answers with no body. */
    @Test
    fun registersADeviceForPush() {
        val device = PushDeviceWrite(platform = PushDeviceWritePlatform.IOS, token = "ab")
        exchange("POST /api/workspaces/w1/inbox/devices", "", status = 204) {
            registerPushDevice("w1", device)
        }
    }

    /** The answer's shape depends on the request, so the client has to tell them apart. */
    @Test
    fun tellsTheKindsOfTeamConfigApart() {
        val (shared) =
            exchange(
                "GET /api/workspaces/w1/teams/config?share_workspace_rows=true",
                """{"workspace_statuses":[],"workspace_labels":[],"teams":[]}""",
            ) { listTeamConfig("w1", shareWorkspaceRows = true) }
        assertTrue(shared is SharedTeamConfigListRead)

        val (full) =
            exchange("GET /api/workspaces/w1/teams/config", """{"teams":[]}""") {
                listTeamConfig("w1")
            }
        assertTrue(full is TeamConfigListRead)
    }

    /** A value added after the app was built is kept as it is. */
    @Test
    fun readsAValueItDoesNotKnow() {
        val platform = apiJson.decodeFromString(PushDeviceWritePlatform.serializer(), "\"watch\"")
        assertEquals("watch", platform.value)
    }

    private companion object {
        /** A timestamp as the API writes it, with microseconds and an offset. */
        const val TIMESTAMP: String = "2026-12-09T06:21:23.945877+00:00"

        /** An issue as the API writes it. */
        const val ISSUE: String =
            """{"id":"i1","key":"STUP-805","number":805,"title":"Generate the client",""" +
                """"priority":"high","status_id":"s1","team_id":"t1","workspace_id":"w1",""" +
                """"created_by":"u1","progress":{},"assignee_id":"u2","due_date":null,""" +
                """"created_at":"$TIMESTAMP","updated_at":"$TIMESTAMP"}"""
    }
}
