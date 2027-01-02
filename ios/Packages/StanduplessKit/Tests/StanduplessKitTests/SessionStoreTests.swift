import Foundation
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// Covers the tokens of one session from sign-in to sign-out.
@Suite("Session store", .timeLimit(.minutes(1)))
struct SessionStoreTests {
    /// The server.
    private let server = FakeServer()

    /// The saved session.
    private let vault = FakeVault()

    /// The sessions that were reported as over.
    private let ends = EndLog()

    /// Makes a store for the session whose refresh token is `r0`.
    ///
    /// - Parameter accessToken: The access token to start with.
    /// - Returns: The store.
    /// - Throws: An error when the session cannot be saved.
    private func makeStore(accessToken: String? = nil) throws -> SessionStore {
        let session = StoredSession(
            refreshToken: try #require(RefreshToken(cookie: "wp_refresh=r0"))
        )
        try vault.replace(with: session)
        let host = try #require(APIServer(appHost: "standupless.dev"))
        let api = SessionAPI(server: host) { [server] in try await server.answer($0) }
        return SessionStore(
            session: session,
            accessToken: accessToken.map(Secret.init),
            api: api,
            vault: vault
        ) { [ends] id in await ends.add(id) }
    }

    /// The saved refresh cookie.
    private var saved: String? {
        vault.stored?.refreshToken.cookie.value
    }

    /// The first token after a launch comes from a refresh, and the new refresh token is kept.
    @Test("Gets a token after a launch and saves the new refresh token")
    func refreshesAfterLaunch() async throws {
        let store = try makeStore()

        #expect(try await store.accessToken() == "a1")
        #expect(saved == "wp_refresh=r1")
        #expect(try await store.accessToken() == "a1")
        #expect(await server.log == ["refresh r0"])
    }

    /// Two refreshes with one token could end the session.
    @Test("Shares one refresh between everyone who asks")
    func sharesRefresh() async throws {
        let store = try makeStore(accessToken: "old")

        let tokens = try await withThrowingTaskGroup(of: String?.self) { group in
            for _ in 0..<20 {
                group.addTask { try await store.refreshAccessToken() }
            }
            return try await group.reduce(into: Set()) { $0.insert($1) }
        }

        #expect(await server.mostRefreshesAtOnce == 1)
        #expect(tokens.contains("a1"))
        #expect(await server.revoked.isEmpty)
    }

    /// Each client only coalesces its own refreshes, so the store has to do it across clients.
    @Test("Keeps two clients of one session from refreshing at once")
    func sharesRefreshAcrossClients() async throws {
        let store = try makeStore(accessToken: "old")
        let api = try #require(APIServer(appHost: "standupless.dev"))
        let clients = [
            Client(server: api, tokens: store, transport: server),
            Client(server: api, tokens: store, transport: server),
        ]
        let gate = Gate()
        await server.hold(at: gate)

        try await withThrowingTaskGroup(of: Void.self) { group in
            for client in clients {
                group.addTask { _ = try await client.listWorkspacesApiWorkspacesGet().ok }
            }
            await gate.arrival()
            await gate.open()
            try await group.waitForAll()
        }

        #expect(await server.mostRefreshesAtOnce == 1)
        #expect(await server.revoked.isEmpty)
    }

    /// A lost answer is asked for again at once, whether or not the token was used.
    @Test(
        "Survives one lost answer",
        arguments: [FakeServer.Mishap.requestLost, .answerLost, .status(500)]
    )
    func survivesLostAnswer(mishap: FakeServer.Mishap) async throws {
        let store = try makeStore()
        await server.plan(mishap)

        #expect(try await store.accessToken()?.hasPrefix("a") == true)
        #expect(await server.log == ["refresh r0", "refresh r0"])
        #expect(await server.revoked.isEmpty)
    }

    /// Being offline is not being signed out.
    @Test("Keeps the session when no answer arrives at all")
    func keepsSessionOffline() async throws {
        let store = try makeStore()
        await server.plan(.requestLost, .requestLost)

        await #expect(throws: RefreshError.noAnswer(.notConnectedToInternet)) {
            try await store.accessToken()
        }
        #expect(saved == "wp_refresh=r0")
        #expect(await ends.ids.isEmpty)

        #expect(try await store.accessToken() == "a1")
    }

    /// Both answers can be lost after the token was used. Only then is the session really over,
    /// and only the server gets to say so.
    @Test("Lets the server end a session whose new token was lost for good")
    func endsWhenNewTokenIsLost() async throws {
        let store = try makeStore()
        let id = try #require(vault.stored?.id)
        await server.plan(.answerLost, .answerLost)
        await #expect(throws: RefreshError.self) { try await store.accessToken() }
        #expect(vault.stored != nil)

        await server.forgetUsedTokens()

        #expect(try await store.accessToken() == nil)
        #expect(vault.stored == nil)
        #expect(await ends.ids == [id])
    }

    /// A refusal that is not about the session is neither repeated nor taken as signed out.
    @Test("Keeps the session on other refusals", arguments: [401, 403, 429])
    func keepsSessionOnRefusal(status: Int) async throws {
        let store = try makeStore()
        await server.plan(.status(status))

        await #expect(throws: RefreshError.refused(status: status)) {
            try await store.accessToken()
        }
        #expect(await server.log == ["refresh r0"])
        #expect(vault.stored != nil)
    }

    /// A Keychain failure must not lose the only copy of the new token.
    @Test("Goes on from memory when saving fails, and saves later")
    func savesLater() async throws {
        let store = try makeStore()
        vault.setFails(true)
        #expect(try await store.accessToken() == "a1")

        vault.setFails(false)
        #expect(saved == "wp_refresh=r0")
        #expect(try await store.accessToken() == "a1")
        #expect(saved == "wp_refresh=r1")
    }

    /// Signing out removes everything here and ends the session on the server.
    @Test("Signs out here and on the server")
    func signsOut() async throws {
        let store = try makeStore(accessToken: "a0")

        try await store.signOut { tokens in
            #expect((try? await tokens.accessToken()) == "a0")
        }

        #expect(vault.stored == nil)
        #expect(await ends.ids.count == 1)
        #expect(await server.revoked == ["a"])
        #expect(try await store.accessToken() == nil)
        #expect(try await store.refreshAccessToken() == nil)
    }

    /// The network must not keep anyone from signing out.
    @Test("Does not wait long for the server")
    func signsOutWithoutServer() async throws {
        let store = try makeStore(accessToken: "a0")
        let gate = Gate()

        try await store.signOut(limit: .milliseconds(20)) { _ in await gate.pass() }

        #expect(vault.stored == nil)
        #expect(try await store.accessToken() == nil)
        await gate.open()
    }

    /// The caller learns that the session may still be on the device, after all else was done.
    @Test("Reports a session that could not be removed")
    func reportsFailedRemoval() async throws {
        let store = try makeStore(accessToken: "a0")
        vault.setFails(true)

        await #expect(throws: KeychainError.self) { try await store.signOut { _ in } }

        #expect(await server.revoked == ["a"])
        #expect(await ends.ids.count == 1)
        #expect(try await store.accessToken() == nil)
    }

    /// A refresh that is answered after the sign-out brings back neither token.
    @Test("Drops a refresh that ends after the sign-out")
    func dropsLateRefresh() async throws {
        let store = try makeStore(accessToken: "a0")
        let gate = Gate()
        await server.hold(at: gate)
        async let late = store.refreshAccessToken()
        await gate.arrival()

        try await store.signOut(limit: .milliseconds(20)) { _ in }
        await gate.open()

        #expect(try await late == nil)
        #expect(vault.stored == nil)
        #expect(try await store.accessToken() == nil)
    }

    /// `dump` walks into an object's properties, so the tokens there must not show.
    @Test("Never shows a token")
    func hidesTokens() async throws {
        let store = try makeStore(accessToken: "access-value")
        var text = "\(store)" + String(reflecting: store)
        dump(store, to: &text)
        dump(vault.stored, to: &text)

        #expect(!text.contains("access-value"))
        #expect(!text.contains("wp_refresh"))
    }
}

/// Remembers which sessions were reported as over.
actor EndLog {
    /// The sessions, in order.
    private(set) var ids: [UUID] = []

    /// Adds a session.
    ///
    /// - Parameter id: The session.
    func add(_ id: UUID) {
        ids.append(id)
    }
}
