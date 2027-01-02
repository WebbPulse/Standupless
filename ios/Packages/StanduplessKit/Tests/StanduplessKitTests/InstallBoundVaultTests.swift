import Foundation
import Security
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// Covers what happens to a session when the app is removed and installed again.
@Suite("Session of one install")
struct InstallBoundVaultTests {
    /// The Keychain, which outlives the app.
    private let keychain = FakeVault()

    /// A launch is not an install.
    @Test("Restores the session on the next launch")
    func restores() throws {
        let marker = Self.newMarker()
        let session = try Self.session()
        try install(keychain, marker: marker).replace(with: session)

        #expect(try install(keychain, marker: marker).load() == session)
        #expect(keychain.stored == session)
    }

    /// Whoever installs the app next may be somebody else.
    @Test("Removes a session of an earlier install")
    func removesEarlier() throws {
        try install(keychain, marker: Self.newMarker()).replace(with: Self.session())

        #expect(try install(keychain, marker: Self.newMarker()).load() == nil)
        #expect(keychain.stored == nil)
    }

    /// A locked Keychain does not mean signed out.
    @Test("Removes nothing when the Keychain cannot be read")
    func keepsUnreadable() throws {
        let session = try Self.session()
        try keychain.replace(with: session)
        keychain.setFails(true)

        #expect(throws: KeychainError.self) {
            try install(keychain, marker: Self.newMarker()).load()
        }
        keychain.setFails(false)
        #expect(keychain.stored == session)
    }

    /// The earlier owner's session should not live on.
    @Test("Ends a session of an earlier install on the server", .timeLimit(.minutes(1)))
    func endsEarlier() async throws {
        let (requests, sent) = AsyncStream.makeStream(of: URLRequest.self)
        let server = try #require(APIServer(appHost: "standupless.dev"))
        let api = SessionAPI(server: server) { request in
            sent.yield(request)
            throw URLError(.notConnectedToInternet)
        }
        try keychain.replace(with: Self.session())

        #expect(try InstallBoundVault(keychain, api: api, marker: Self.newMarker()).load() == nil)

        let request = await requests.first { _ in true }
        #expect(request?.url?.path() == "/api/auth/logout")
        #expect(request?.value(forHTTPHeaderField: "Cookie") == "wp_refresh=r1")
    }

    /// Trying again would fail on every launch, so the next sign-in has to get past the item.
    @Test("Counts a damaged item as signed out, and replaces it at the next sign-in")
    func replacesDamaged() throws {
        let items = Self.damagedKeychain()
        let real = try Self.keychainVault(on: items)
        let vault = try install(real, marker: Self.newMarker())
        let session = try Self.session()

        #expect(throws: KeychainError(status: errSecDecode)) { try real.load() }
        #expect(try vault.load() == nil)
        try vault.replace(with: session)

        #expect(try vault.load() == session)
        #expect(items.items.count == 1)
    }

    /// Without its marker, the session would be gone at the next launch.
    @Test("Does not save a session when this install cannot be marked")
    func needsMarker() throws {
        let file = URL.temporaryDirectory.appending(path: UUID().uuidString)
        try Data().write(to: file)
        let vault = try install(keychain, marker: file.appending(path: "folder/marker"))

        #expect(throws: CocoaError.self) { try vault.replace(with: Self.session()) }
        #expect(keychain.stored == nil)
    }

    /// A retry would never end, and the damaged item is only replaced, not thrown away.
    @MainActor
    @Test("Shows sign-in at launch when the stored item is damaged", .timeLimit(.minutes(1)))
    func launchesDamaged() async throws {
        let items = Self.damagedKeychain()
        let app = try self.app(on: Self.keychainVault(on: items))

        app.start()
        try await Self.finishClearing(app)
        #expect(items.items.first?[kSecAttrAccount] as? String == "not an id")

        let session = try SignedInSession.start(
            refreshToken: Self.session().refreshToken,
            accessToken: Secret("a1"),
            services: app.services
        )
        app.signedIn(session)

        #expect(items.items.count == 1)
        #expect(items.items.first?[kSecAttrAccount] as? String == session.id.uuidString)
    }

    /// The Keychain cannot be read until the device was unlocked once.
    @MainActor
    @Test("Keeps the session through a failure that passes")
    func launchesLocked() throws {
        let app = try self.app(on: keychain)
        let saved = try SignedInSession.start(
            refreshToken: Self.session().refreshToken,
            accessToken: Secret("a1"),
            services: app.services
        )
        keychain.setFails(true)
        app.start()
        guard case .unreadable = app.phase else {
            Issue.record("The failure does not show")
            return
        }

        keychain.setFails(false)
        #expect(keychain.stored?.id == saved.id)
        app.start()
        guard case .signedIn(let account) = app.phase else {
            Issue.record("The session was not restored")
            return
        }
        #expect(account.id == saved.id)
    }

    /// Web data of an earlier install's account must not wait for the next one.
    @MainActor
    @Test("Clears web data before sign-in shows after a reinstall", .timeLimit(.minutes(1)))
    func clearsWebData() async throws {
        try install(keychain, marker: Self.newMarker()).replace(with: Self.session())
        let clearing = Gate()
        let app = try self.app(on: keychain) { await clearing.pass() }

        app.start()
        #expect(keychain.stored == nil)
        await clearing.arrival()
        guard case .signingOut = app.phase else {
            Issue.record("The app does not wait for the clearing")
            return
        }

        await clearing.open()
        try await Self.finishClearing(app)
        #expect(await clearing.arrivals == 1)
    }

    /// Waits while an app removes web data, and checks that it then offers sign-in.
    ///
    /// - Parameter app: The app.
    /// - Throws: An error when the app does not offer sign-in.
    @MainActor
    private static func finishClearing(_ app: AppModel) async throws {
        while case .signingOut = app.phase {
            await Task.yield()
        }
        guard case .signedOut = app.phase else {
            Issue.record("Sign-in does not show")
            throw CancellationError()
        }
    }

    /// Makes an app that has not started yet, without a network.
    ///
    /// - Parameters:
    ///   - vault: Keeps the sessions of every install.
    ///   - clearWebData: Stands in for removing what web pages stored.
    /// - Returns: The app's state.
    /// - Throws: An error when the server or the settings are not usable.
    @MainActor
    private func app(
        on vault: any SessionVault,
        clearWebData: @escaping @MainActor () async -> Void = {}
    ) throws -> AppModel {
        let server = try #require(APIServer(appHost: "standupless.dev"))
        return AppModel(
            host: "standupless.dev",
            api: SessionAPI(server: server) { _ in throw URLError(.notConnectedToInternet) },
            vault: try install(vault, marker: Self.newMarker()),
            defaults: try AppHarness.emptyDefaults(),
            clearWebData: clearWebData
        )
    }

    /// Makes a Keychain whose session item cannot be decoded.
    ///
    /// - Returns: The Keychain.
    private static func damagedKeychain() -> FakePendingKeychain {
        let items = FakePendingKeychain()
        _ = items.keychain.add([
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: "session.standupless.dev",
            kSecAttrAccount: "not an id",
            kSecValueData: Data([0xFF]),
        ])
        return items
    }

    /// Makes the app's own vault on a stand-in Keychain.
    ///
    /// - Parameter items: The Keychain.
    /// - Returns: The vault.
    /// - Throws: An error when the environment is not valid.
    private static func keychainVault(
        on items: FakePendingKeychain
    ) throws -> KeychainSessionVault {
        let environment = try AppEnvironment(info: [
            "StanduplessAppHost": "standupless.dev", "StanduplessURLScheme": "standupless",
        ])
        return KeychainSessionVault(environment: environment, keychain: items.keychain)
    }

    /// Makes the vault of one install, without a network.
    ///
    /// - Parameters:
    ///   - vault: Keeps the sessions.
    ///   - marker: The install's marker.
    /// - Returns: The vault.
    /// - Throws: An error when the server is not usable.
    private func install(_ vault: any SessionVault, marker: URL) throws -> InstallBoundVault {
        let server = try #require(APIServer(appHost: "standupless.dev"))
        let api = SessionAPI(server: server) { _ in throw URLError(.notConnectedToInternet) }
        return InstallBoundVault(vault, api: api, marker: marker)
    }

    /// Names a marker in a folder that does not exist yet, as after an install.
    ///
    /// - Returns: The marker.
    private static func newMarker() -> URL {
        .temporaryDirectory.appending(path: UUID().uuidString).appending(path: "marker")
    }

    /// Makes a session.
    ///
    /// - Returns: The session.
    /// - Throws: An error when its token is not usable.
    private static func session() throws -> StoredSession {
        StoredSession(refreshToken: try #require(RefreshToken(cookie: "wp_refresh=r1")))
    }
}
