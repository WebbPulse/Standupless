import Foundation
import StanduplessKit

import struct os.OSAllocatedUnfairLock

/// Counts how often the saved session is read from another vault.
final class CountingVault: SessionVault {
    /// The vault that keeps the session.
    private let vault: any SessionVault

    /// How often the session was read.
    private let count = OSAllocatedUnfairLock(initialState: 0)

    /// How often the session was read.
    var loads: Int {
        count.withLock { $0 }
    }

    /// Creates the counter.
    ///
    /// - Parameter vault: The vault that keeps the session.
    init(_ vault: any SessionVault) {
        self.vault = vault
    }

    /// Reads the session and counts it.
    func load() throws -> StoredSession? {
        count.withLock { $0 += 1 }
        return try vault.load()
    }

    /// Saves a session in place of any other.
    func replace(with session: StoredSession) throws {
        try vault.replace(with: session)
    }

    /// Saves a session's new token if it is the stored one.
    func update(_ session: StoredSession) throws {
        try vault.update(session)
    }

    /// Removes the session if it is the stored one.
    func remove(_ id: UUID) throws {
        try vault.remove(id)
    }
}
