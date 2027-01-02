import Foundation
import Security

/// Keeps a session only as long as the app stays installed.
///
/// The Keychain outlives the app. A marker file goes with the app, so a session without one is
/// from an earlier install and is removed instead of restored. An item that can never be read
/// counts as signed out, and the next sign-in replaces it.
public struct InstallBoundVault: SessionVault {
    /// Keeps the sessions.
    private let vault: any SessionVault

    /// The file that says that this install saved a session.
    private let marker: URL

    /// Creates the vault with its marker in the app's own storage.
    ///
    /// - Parameter vault: Keeps the sessions.
    public init(_ vault: any SessionVault) {
        self.init(
            vault,
            marker: .applicationSupportDirectory.appending(path: "session-of-this-install")
        )
    }

    /// Creates the vault.
    ///
    /// - Parameters:
    ///   - vault: Keeps the sessions.
    ///   - marker: The file that says that this install saved a session.
    init(_ vault: any SessionVault, marker: URL) {
        self.vault = vault
        self.marker = marker
    }

    /// Reads the session, or removes it when it is from an earlier install.
    public func load() throws -> StoredSession? {
        let stored: StoredSession?
        do {
            stored = try vault.load()
        } catch let error as KeychainError where error.status == errSecDecode {
            return nil
        }
        guard let session = stored else {
            return nil
        }
        do {
            _ = try marker.resourceValues(forKeys: [.isRegularFileKey])
            return session
        } catch CocoaError.fileReadNoSuchFile {
            try vault.remove(session.id)
            return nil
        }
    }

    /// Marks this install, then saves a new sign-in and removes any earlier one.
    public func replace(with session: StoredSession) throws {
        try FileManager.default.createDirectory(
            at: marker.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        try Data().write(to: marker)
        try vault.replace(with: session)
    }

    /// Saves a session's new token, if that session is still the stored one.
    public func update(_ session: StoredSession) throws {
        try vault.update(session)
    }

    /// Removes one session and leaves any other alone.
    public func remove(_ id: UUID) throws {
        try vault.remove(id)
    }
}
