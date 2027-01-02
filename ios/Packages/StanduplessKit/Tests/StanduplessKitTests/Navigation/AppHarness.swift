import Foundation
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// An app on a fake server, a fake vault and settings of its own.
@MainActor
struct AppHarness {
    /// The app's state.
    let model: AppModel

    /// The saved session.
    let vault: FakeVault

    /// Creates an app that has not started yet.
    ///
    /// - Parameters:
    ///   - backend: Answers the API calls.
    ///   - vault: The saved session, which can come from an earlier app.
    ///   - defaults: The settings, which can come from an earlier app.
    /// - Throws: An error when the server's address is not valid.
    init(
        backend: FakeBackend,
        vault: FakeVault = FakeVault(),
        defaults: UserDefaults? = nil
    ) throws {
        self.vault = vault
        let server = try #require(APIServer(appHost: "standupless.dev"))
        let sessions = FakeServer()
        model = AppModel(
            host: "standupless.dev",
            api: SessionAPI(server: server) { try await sessions.answer($0) },
            vault: vault,
            transport: backend,
            defaults: try defaults ?? Self.emptyDefaults()
        )
    }

    /// Makes settings that nothing else uses.
    ///
    /// - Returns: The settings.
    /// - Throws: An error when they cannot be made.
    static func emptyDefaults() throws -> UserDefaults {
        try #require(UserDefaults(suiteName: "navigation-tests-\(UUID().uuidString)"))
    }

    /// Makes a session without showing it.
    ///
    /// - Returns: The session.
    /// - Throws: An error when it cannot be saved.
    func makeSession() throws -> SignedInSession {
        try .start(
            refreshToken: try #require(RefreshToken(cookie: "wp_refresh=r0")),
            accessToken: Secret("a0"),
            services: model.services
        )
    }

    /// Signs in and loads the workspaces.
    ///
    /// - Returns: The account on screen.
    /// - Throws: An error when nobody is signed in afterwards.
    func signIn() async throws -> AccountModel {
        model.signedIn(try makeSession())
        let account = try #require(account)
        await account.load()
        return account
    }

    /// The account on screen, if somebody is signed in.
    var account: AccountModel? {
        if case .signedIn(let account) = model.phase {
            account
        } else {
            nil
        }
    }
}
