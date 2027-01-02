import Foundation
import Security
import StanduplessKit

import struct os.OSAllocatedUnfairLock

/// Keeps the session in memory and can be made to fail.
final class FakeVault: SessionVault {
    /// What is stored, and whether calls fail.
    private let state = OSAllocatedUnfairLock<(stored: StoredSession?, fails: Bool)>(
        initialState: (nil, false)
    )

    /// The stored session.
    var stored: StoredSession? {
        state.withLock { $0.stored }
    }

    /// Makes calls fail, as when the Keychain is not available.
    ///
    /// - Parameter fails: Whether to fail.
    func setFails(_ fails: Bool) {
        state.withLock { $0.fails = fails }
    }

    /// Reads the session.
    func load() throws -> StoredSession? {
        try change { $0 }
    }

    /// Saves a session in place of any other.
    func replace(with session: StoredSession) throws {
        try change { $0 = session }
    }

    /// Saves a session's new token if it is the stored one.
    func update(_ session: StoredSession) throws {
        try change { stored in
            guard stored?.id == session.id else {
                throw KeychainError(status: errSecItemNotFound)
            }
            stored = session
        }
    }

    /// Removes the session if it is the stored one.
    func remove(_ id: UUID) throws {
        try change { stored in
            if stored?.id == id {
                stored = nil
            }
        }
    }

    /// Works on what is stored, or fails.
    ///
    /// - Parameter body: The work.
    /// - Returns: What the work answers.
    /// - Throws: An error when the vault was made to fail or the work fails.
    private func change<Answer: Sendable>(
        _ body: @Sendable (inout StoredSession?) throws -> Answer
    ) throws -> Answer {
        try state.withLock { state in
            if state.fails {
                throw KeychainError(status: errSecInteractionNotAllowed)
            }
            return try body(&state.stored)
        }
    }
}
