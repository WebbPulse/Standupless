import Foundation
import Security

import struct os.OSAllocatedUnfairLock

@testable import StanduplessKit

/// Stands in for the Keychain that holds the verifier of a browser sign-in.
final class FakePendingKeychain: Sendable {
    /// The items, and the status that deleting fails with.
    private let state = OSAllocatedUnfairLock<(items: [Keychain.Item], failure: OSStatus?)>(
        uncheckedState: ([], nil)
    )

    /// Every item.
    var items: [Keychain.Item] {
        state.withLockUnchecked { $0.items }
    }

    /// Makes deleting fail from now on.
    ///
    /// - Parameter status: The status to fail with.
    func failDeleting(with status: OSStatus) {
        state.withLock { $0.failure = status }
    }

    /// The calls that work on these items.
    var keychain: Keychain {
        Keychain(
            add: { item in
                self.state.withLockUnchecked { $0.items.append(item) }
                return errSecSuccess
            },
            update: { _, _ in errSecUnimplemented },
            delete: { query in
                self.state.withLockUnchecked { state in
                    if let failure = state.failure {
                        return failure
                    }
                    let count = state.items.count
                    state.items.removeAll { Self.matches($0, query) }
                    return state.items.count < count ? errSecSuccess : errSecItemNotFound
                }
            },
            copy: { query in
                let item = self.items.first { Self.matches($0, query) }
                return (item == nil ? errSecItemNotFound : errSecSuccess, item)
            }
        )
    }

    /// Says whether a query matches an item.
    ///
    /// - Parameters:
    ///   - item: The item.
    ///   - query: The query.
    /// - Returns: `true` when every search term that is given is equal.
    private static func matches(_ item: Keychain.Item, _ query: Keychain.Item) -> Bool {
        [kSecClass, kSecAttrService, kSecAttrAccount].allSatisfy { key in
            query[key] == nil || query[key] as? String == item[key] as? String
        }
    }
}
