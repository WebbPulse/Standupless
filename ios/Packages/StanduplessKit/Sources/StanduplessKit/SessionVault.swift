import Foundation
import StanduplessAPI

/// A signed-in session in the form that outlives the app.
public struct StoredSession: Equatable, Sendable {
    /// Names this sign-in on this device. It means nothing to the server.
    public let id: UUID

    /// The token that keeps the session going.
    public var refreshToken: RefreshToken

    /// Creates a session.
    ///
    /// - Parameters:
    ///   - id: Names this sign-in. Leave it out for a new one.
    ///   - refreshToken: The token that keeps the session going.
    public init(id: UUID = UUID(), refreshToken: RefreshToken) {
        self.id = id
        self.refreshToken = refreshToken
    }
}

/// Keeps the signed-in session between launches.
public protocol SessionVault: Sendable {
    /// Reads the session.
    ///
    /// - Returns: The session, or `nil` when nobody is signed in.
    /// - Throws: An error when it cannot be read now, which does not mean signed out.
    func load() throws -> StoredSession?

    /// Saves a new sign-in and removes any earlier one.
    ///
    /// - Parameter session: The new session.
    /// - Throws: An error when it was not saved.
    func replace(with session: StoredSession) throws

    /// Saves a session's new token. It must fail when that session is no longer stored, so that a
    /// late answer for one account cannot overwrite the next one.
    ///
    /// - Parameter session: The session with its new token.
    /// - Throws: An error when it was not saved.
    func update(_ session: StoredSession) throws

    /// Removes one session and leaves any other alone.
    ///
    /// - Parameter id: The session to remove.
    /// - Throws: An error when it may still be there.
    func remove(_ id: UUID) throws
}
