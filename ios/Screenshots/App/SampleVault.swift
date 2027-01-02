import Foundation
import StanduplessKit

import struct os.OSAllocatedUnfairLock

/// Keeps the sample session in memory.
final class SampleVault: SessionVault {
    /// The stored session.
    private let stored: OSAllocatedUnfairLock<StoredSession?>

    /// Creates the vault.
    ///
    /// - Parameter session: The session it starts with, or `nil` when nobody is signed in.
    init(session: StoredSession?) {
        stored = OSAllocatedUnfairLock(initialState: session)
    }

    /// Reads the session.
    func load() -> StoredSession? {
        stored.withLock { $0 }
    }

    /// Saves a session in place of any other.
    func replace(with session: StoredSession) {
        stored.withLock { $0 = session }
    }

    /// Saves a session's new token. Only one session ever exists here.
    func update(_ session: StoredSession) {
        stored.withLock { $0 = session }
    }

    /// Removes the session if it is the stored one.
    func remove(_ id: UUID) {
        stored.withLock { stored in
            if stored?.id == id {
                stored = nil
            }
        }
    }
}
