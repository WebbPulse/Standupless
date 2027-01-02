import Foundation
import HTTPTypes
import OpenAPIRuntime
import StanduplessAPI
import Testing

/// Covers signing requests and recovering from an expired token.
@Suite("Bearer token middleware")
struct BearerTokenMiddlewareTests {
    /// A failure to refresh that is not the end of the session.
    private struct Offline: Error {}

    /// The body of a successful unread count.
    private static let count = #"{"unread":3}"#

    /// A server that accepts only the token `new`.
    private static func acceptingNew() -> StubTransport {
        StubTransport { request in
            request.headerFields[.authorization] == "Bearer new"
                ? (.ok, count) : (.unauthorized, "{}")
        }
    }

    /// Makes the call every test uses.
    ///
    /// - Parameter client: The client to call with.
    /// - Returns: What the API answered.
    /// - Throws: An error from the client.
    private static func call(
        _ client: Client
    ) async throws -> Operations.UnreadCountApiWorkspacesWorkspaceIdInboxCountGet.Output {
        try await client.unreadCountApiWorkspacesWorkspaceIdInboxCountGet(
            path: .init(workspaceId: "w1")
        )
    }

    /// A request carries the current token.
    @Test("Adds the token")
    func addsToken() async throws {
        let transport = StubTransport { _ in (.ok, Self.count) }
        let tokens = StubTokens(current: "old")
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        _ = try await Self.call(client).ok

        #expect(await transport.authorizations == ["Bearer old"])
        #expect(await tokens.refreshCount == 0)
    }

    /// With nobody signed in there is nothing to send and nothing to refresh.
    @Test("Sends no token when signed out")
    func signedOut() async throws {
        let transport = Self.acceptingNew()
        let tokens = StubTokens(current: nil)
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        #expect(try await Self.isUnauthorized(client))

        #expect(await transport.authorizations == [nil])
        #expect(await tokens.refreshCount == 0)
    }

    /// An expired token costs one refresh and one more request.
    @Test("Refreshes and retries after a 401")
    func refreshesAndRetries() async throws {
        let transport = Self.acceptingNew()
        let tokens = StubTokens(current: "old") { "new" }
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        _ = try await Self.call(client).ok

        #expect(await transport.authorizations == ["Bearer old", "Bearer new"])
        #expect(await tokens.refreshCount == 1)
    }

    /// A server that refuses every token must not cause a loop.
    @Test("Never retries twice")
    func neverRetriesTwice() async throws {
        let transport = StubTransport { _ in (.unauthorized, "{}") }
        let tokens = StubTokens(current: "old") { "new" }
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        #expect(try await Self.isUnauthorized(client))

        #expect(await transport.requests.count == 2)
        #expect(await tokens.refreshCount == 1)
    }

    /// The caller sees the API's own 401 when the session is over.
    @Test("Answers the 401 when the session is over")
    func sessionOver() async throws {
        let transport = Self.acceptingNew()
        let tokens = StubTokens(current: "old")
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        #expect(try await Self.isUnauthorized(client))

        #expect(await transport.requests.count == 1)
        #expect(await tokens.refreshCount == 1)
    }

    /// Being offline must not look like being signed out, and the error must not hold the token.
    @Test("Throws when the refresh fails, without the token")
    func refreshFails() async throws {
        let transport = Self.acceptingNew()
        let tokens = StubTokens(current: "old-secret") { throw Offline() }
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        let error = await #expect(throws: ClientError.self) {
            try await Self.call(client)
        }

        #expect(error?.underlyingError is Offline)
        #expect(error.map { String(describing: $0).contains("old-secret") } == false)
        #expect(await transport.requests.count == 1)
    }

    /// Using a refresh token twice ends the session, so requests that fail together share one.
    @Test("Shares one refresh between concurrent 401s")
    func sharesRefresh() async throws {
        let transport = Self.acceptingNew()
        let tokens = StubTokens(current: "old") {
            while await transport.requests.count < 8 {
                await Task.yield()
            }
            return "new"
        }
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        try await withThrowingTaskGroup { group in
            for _ in 0..<8 {
                group.addTask { _ = try await Self.call(client).ok }
            }
            try await group.waitForAll()
        }

        #expect(await transport.requests.count == 16)
        #expect(await tokens.refreshCount == 1)
    }

    /// A 401 that arrives after someone else's refresh uses the token that is already there.
    @Test("Does not refresh again when the token already changed")
    func usesNewerToken() async throws {
        let tokens = StubTokens(current: "old")
        let transport = StubTransport { request in
            guard request.headerFields[.authorization] == "Bearer new" else {
                await tokens.replace(with: "new")
                return (.unauthorized, "{}")
            }
            return (.ok, Self.count)
        }
        let client = Client(server: try .production(), tokens: tokens, transport: transport)

        _ = try await Self.call(client).ok

        #expect(await transport.authorizations == ["Bearer old", "Bearer new"])
        #expect(await tokens.refreshCount == 0)
    }

    /// The token goes to the API's exact origin and nowhere else.
    @Test(
        "Sends no token to another server",
        arguments: [
            "https://api.staging.standupless.dev",
            "https://api.standupless.dev.example.com",
            "https://standupless.dev",
            "http://api.standupless.dev",
            "https://api.standupless.dev:8443",
        ]
    )
    func otherServers(address: String) async throws {
        let transport = Self.acceptingNew()
        let tokens = StubTokens(current: "old") { "new" }
        let client = Client(
            serverURL: try #require(URL(string: address)),
            transport: transport,
            middlewares: [BearerTokenMiddleware(server: try .production(), tokens: tokens)]
        )

        #expect(try await Self.isUnauthorized(client))

        #expect(await transport.authorizations == [nil])
        #expect(await tokens.refreshCount == 0)
    }

    /// Makes the call and says whether the API answered 401.
    ///
    /// - Parameter client: The client to call with.
    /// - Returns: `true` for a 401.
    /// - Throws: An error from the client.
    private static func isUnauthorized(_ client: Client) async throws -> Bool {
        guard case .undocumented(statusCode: 401, _) = try await call(client) else {
            return false
        }
        return true
    }
}
