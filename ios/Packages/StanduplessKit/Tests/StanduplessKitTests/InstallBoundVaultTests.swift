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
        let environment = try AppEnvironment(info: [
            "StanduplessAppHost": "standupless.dev", "StanduplessURLScheme": "standupless",
        ])
        let items = FakePendingKeychain()
        let damaged: Keychain.Item = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: "session.standupless.dev",
            kSecAttrAccount: "not an id",
            kSecValueData: Data([0xFF]),
        ]
        #expect(items.keychain.add(damaged) == errSecSuccess)
        let real = KeychainSessionVault(environment: environment, keychain: items.keychain)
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
