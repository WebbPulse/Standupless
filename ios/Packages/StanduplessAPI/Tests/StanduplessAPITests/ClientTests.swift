import Foundation
import HTTPTypes
import OpenAPIRuntime
import StanduplessAPI
import Testing

/// Covers one call in each domain, with answers shaped like the API's own.
@Suite("API client")
struct ClientTests {
    /// A timestamp as the API writes it, with microseconds and an offset.
    private static let timestamp = "2026-12-09T06:21:23.945877+00:00"

    /// An issue with a mix of set, `null` and missing values.
    private static let issue = """
        {"id":"i1","key":"STUP-805","number":805,"title":"Generate the client","priority":"high",\
        "status_id":"s1","team_id":"t1","workspace_id":"w1","created_by":"u1","progress":{},\
        "assignee_id":"u2","due_date":null,"created_at":"\(timestamp)","updated_at":"\(timestamp)"}
        """

    /// Creates a client whose every request gets the same answer.
    ///
    /// - Parameters:
    ///   - status: The status to answer with.
    ///   - json: The body to answer with.
    /// - Returns: The client and the transport that records its requests.
    /// - Throws: An error when the API address is not valid.
    private func client(
        answering status: HTTPResponse.Status = .ok,
        _ json: String
    ) throws -> (Client, StubTransport) {
        let transport = StubTransport { _ in (status, json) }
        let client = Client(
            server: try .production(),
            tokens: StubTokens(current: "token"),
            transport: transport
        )
        return (client, transport)
    }

    /// Checks the one request a test made.
    ///
    /// - Parameters:
    ///   - transport: The transport that recorded it.
    ///   - method: The expected method.
    ///   - path: The expected path and query.
    private func expectRequest(
        on transport: StubTransport,
        _ method: HTTPRequest.Method,
        _ path: String
    ) async {
        let requests = await transport.requests
        #expect(requests.map(\.method) == [method])
        #expect(requests.map(\.path) == [path])
    }

    /// The signed-in person.
    @Test("Reads the current user")
    func users() async throws {
        let (client, transport) = try client(
            """
            {"id":"u1","display_name":"Ada","email":"ada@example.com","email_verified":true,\
            "email_notifications":true,"notification_preferences":{}}
            """
        )

        let user = try await client.readCurrentUserApiUsersMeGet().ok.body.json

        #expect(user.displayName == "Ada")
        await expectRequest(on: transport, .get, "/api/users/me")
    }

    /// The workspaces to switch between.
    @Test("Lists workspaces")
    func workspaces() async throws {
        let (client, transport) = try client(
            """
            {"workspaces":[{"id":"w1","name":"WebbPulse","slug":"webbpulse","plan":"free",\
            "created_at":"2026-12-09T06:21:23Z"}]}
            """
        )

        let list = try await client.listWorkspacesApiWorkspacesGet().ok.body.json

        #expect(list.workspaces.map(\.slug) == ["webbpulse"])
        #expect(list.workspaces.first?.createdAt == Date(timeIntervalSince1970: 1_796_797_283))
        await expectRequest(on: transport, .get, "/api/workspaces")
    }

    /// The teams in the sidebar.
    @Test("Lists teams")
    func teams() async throws {
        let (client, transport) = try client(
            """
            {"teams":[{"id":"t1","name":"Standupless","key_prefix":"STUP","workspace_id":"w1",\
            "estimate_scale":"tshirt","created_at":"\(Self.timestamp)",\
            "updated_at":"\(Self.timestamp)"}]}
            """
        )

        let list = try await client.listTeamsApiWorkspacesWorkspaceIdTeamsGet(
            path: .init(workspaceId: "w1")
        ).ok.body.json

        #expect(list.teams.map(\.keyPrefix) == ["STUP"])
        await expectRequest(on: transport, .get, "/api/workspaces/w1/teams")
    }

    /// The saved views of a workspace.
    @Test("Lists views")
    func views() async throws {
        let (client, transport) = try client(#"{"views":[]}"#)

        let list = try await client.listViewsApiWorkspacesWorkspaceIdViewsGet(
            path: .init(workspaceId: "w1")
        ).ok.body.json

        #expect(list.views?.isEmpty == true)
        await expectRequest(on: transport, .get, "/api/workspaces/w1/views")
    }

    /// The projects an issue can belong to.
    @Test("Lists projects")
    func projects() async throws {
        let (client, transport) = try client(#"{"projects":[],"next_cursor":null}"#)

        let list = try await client.listProjectsApiWorkspacesWorkspaceIdProjectsGet(
            path: .init(workspaceId: "w1")
        ).ok.body.json

        #expect(list.projects.isEmpty)
        #expect(list.nextCursor == nil)
        await expectRequest(on: transport, .get, "/api/workspaces/w1/projects")
    }

    /// Nullable values are the ones the generator would leave out without the normalizer.
    @Test("Lists issues with their nullable values")
    func issues() async throws {
        let (client, transport) = try client(
            #"{"issues":[\#(Self.issue)],"next_cursor":"c2","synced_at":"\#(Self.timestamp)"}"#
        )

        let page = try await client.listIssuesApiWorkspacesWorkspaceIdIssuesGet(
            path: .init(workspaceId: "w1"),
            query: .init(teamId: "t1", cursor: "c1")
        ).ok.body.json

        let issue = try #require(page.issues.first)
        #expect(issue.key == "STUP-805")
        #expect(issue.assigneeId == "u2")
        #expect(issue.dueDate == nil)
        #expect(abs(issue.createdAt.timeIntervalSince1970 - 1_796_797_283.945) < 0.001)
        #expect(page.nextCursor == "c2")
        let path = try #require(await transport.requests.first?.path)
        #expect(path.hasPrefix("/api/workspaces/w1/issues?"))
        #expect(path.contains("team_id=t1"))
        #expect(path.contains("cursor=c1"))
    }

    /// A new comment on an issue.
    @Test("Adds a comment")
    func comments() async throws {
        let (client, transport) = try client(
            answering: .created,
            """
            {"comment_id":"c1","body":"Done","author_id":"u1","author":{"user_id":"u1"},\
            "issue_id":"i1","team_id":"t1","workspace_id":"w1","created_at":"\(Self.timestamp)"}
            """
        )

        let comment =
            try await client.createCommentApiWorkspacesWorkspaceIdIssuesIssueIdCommentsPost(
                path: .init(issueId: "i1", workspaceId: "w1"),
                body: .json(.init(body: "Done"))
            ).created.body.json

        #expect(comment.body == "Done")
        await expectRequest(on: transport, .post, "/api/workspaces/w1/issues/i1/comments")
    }

    /// A reaction on a comment.
    @Test("Adds a reaction")
    func reactions() async throws {
        let (client, transport) = try client(#"{"emoji":"👍","count":1}"#)

        let group = try await client.addReactionApiWorkspacesWorkspaceIdReactionsPut(
            path: .init(workspaceId: "w1"),
            body: .json(.init(emoji: "👍", targetId: "c1", targetKind: .comment))
        ).ok.body.json

        #expect(group.count == 1)
        await expectRequest(on: transport, .put, "/api/workspaces/w1/reactions")
    }

    /// A route that answers with no body.
    @Test("Registers a device for push")
    func inbox() async throws {
        let (client, transport) = try client(answering: .noContent, "")

        _ = try await client.registerPushDeviceApiWorkspacesWorkspaceIdInboxDevicesPost(
            path: .init(workspaceId: "w1"),
            body: .json(.init(platform: .ios, token: "abc"))
        ).noContent

        await expectRequest(on: transport, .post, "/api/workspaces/w1/inbox/devices")
    }
}
