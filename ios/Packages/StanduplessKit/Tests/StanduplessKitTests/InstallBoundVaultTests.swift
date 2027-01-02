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
        try InstallBoundVault(keychain, marker: marker).replace(with: session)

        #expect(try InstallBoundVault(keychain, marker: marker).load() == session)
        #expect(keychain.stored == session)
    }

    /// Whoever installs the app next may be somebody else.
    @Test("Removes a session of an earlier install")
    func removesEarlier() throws {
        try InstallBoundVault(keychain, marker: Self.newMarker()).replace(with: Self.session())

        #expect(try InstallBoundVault(keychain, marker: Self.newMarker()).load() == nil)
        #expect(keychain.stored == nil)
    }

    /// A locked Keychain does not mean signed out.
    @Test("Removes nothing when the Keychain cannot be read")
    func keepsUnreadable() throws {
        let session = try Self.session()
        try keychain.replace(with: session)
        keychain.setFails(true)

        #expect(throws: KeychainError.self) {
            try InstallBoundVault(keychain, marker: Self.newMarker()).load()
        }
        keychain.setFails(false)
        #expect(keychain.stored == session)
    }

    /// Trying again would fail on every launch.
    @Test("Counts as signed out when the stored item is damaged")
    func replacesDamaged() throws {
        #expect(try InstallBoundVault(DamagedVault(), marker: Self.newMarker()).load() == nil)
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

/// Holds an item that is not a session.
private struct DamagedVault: SessionVault {
    /// Fails, as for an item that cannot be decoded.
    func load() throws -> StoredSession? {
        throw KeychainError(status: errSecDecode)
    }

    /// Does nothing.
    func replace(with session: StoredSession) {}

    /// Does nothing.
    func update(_ session: StoredSession) {}

    /// Does nothing.
    func remove(_ id: UUID) {}
}
