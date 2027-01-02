import Foundation
import StanduplessAPI
import StanduplessKit
import Testing

/// Covers one client per sign-in, across accounts and launches.
@Suite("Signed-in session", .timeLimit(.minutes(1)))
struct SignedInSessionTests {
    /// The server, with a session for account `a` and one for account `b`.
    private let server = FakeServer(accounts: ["ra": "a", "rb": "b"])

    /// The saved session.
    private let vault = FakeVault()

    /// What the sessions run on.
    private func services() throws -> SessionServices {
        let host = try #require(APIServer(appHost: "standupless.dev"))
        let api = SessionAPI(server: host) { [server] in try await server.answer($0) }
        return SessionServices(api: api, vault: vault, transport: server) { _ in }
    }

    /// Signs an account in.
    ///
    /// - Parameter account: The account, `a` or `b`.
    /// - Returns: The session, whose access token is the account's name and a zero.
    /// - Throws: An error when the session cannot be saved.
    private func signIn(_ account: String) throws -> SignedInSession {
        try .start(
            refreshToken: try #require(RefreshToken(cookie: "wp_refresh=r\(account)")),
            accessToken: Secret("\(account)0"),
            services: services()
        )
    }

    /// The first account's request is refused after the second account signed in. Sending it again
    /// with the second account's token would act as the wrong person.
    @Test("Never retries one account's request with another's token")
    func switchesAccountsMidRequest() async throws {
        await server.accept("b0")
        let first = try signIn("a")
        let gate = Gate()
        await server.hold(at: gate)
        async let late = first.client.listWorkspacesApiWorkspacesGet()
        await gate.arrival()

        try await first.signOut(push: nil)
        let second = try signIn("b")
        await gate.open()

        guard case .undocumented(401, _) = try await late else {
            Issue.record("The old request was not refused")
            return
        }
        _ = try await second.client.listWorkspacesApiWorkspacesGet().ok
        #expect(
            await server.log == ["a0 /api/workspaces", "logout ra", "b0 /api/workspaces"]
        )
        #expect(vault.stored?.refreshToken.cookie.value == "wp_refresh=rb")
    }

    /// Even without a sign-out in between, a late refresh stays with its own account.
    @Test("Keeps a late refresh from overwriting the next account")
    func keepsNextAccount() async throws {
        let first = try signIn("a")
        let gate = Gate()
        await server.hold(at: gate)
        async let late = first.client.listWorkspacesApiWorkspacesGet()
        await gate.arrival()

        _ = try signIn("b")
        await gate.open()

        _ = try await late.ok
        #expect(await server.log == ["a0 /api/workspaces", "refresh ra", "a1 /api/workspaces"])
        #expect(vault.stored?.refreshToken.cookie.value == "wp_refresh=rb")
    }

    /// The next launch goes on with the saved session.
    @Test("Picks up the saved session")
    func restores() async throws {
        #expect(try SignedInSession.restore(services: services()) == nil)
        _ = try signIn("a")

        let restored = try #require(try SignedInSession.restore(services: services()))

        _ = try await restored.client.listWorkspacesApiWorkspacesGet().ok
        #expect(vault.stored?.refreshToken.cookie.value == "wp_refresh=r1")
    }

    /// Push has to stop even when the access token ran out, or the next person sees the
    /// notifications.
    @Test("Stops push before the session ends, with a new token if needed")
    func stopsPush() async throws {
        let session = try signIn("a")

        try await session.signOut(
            push: PushRegistration(workspaceID: "w1", deviceToken: Secret("device"))
        )

        let path = "/api/workspaces/w1/inbox/devices/unregister"
        #expect(
            await server.log == ["a0 \(path)", "refresh ra", "a1 \(path)", "logout r1"]
        )
        #expect(await server.revoked == ["a"])
        #expect(vault.stored == nil)
    }
}
