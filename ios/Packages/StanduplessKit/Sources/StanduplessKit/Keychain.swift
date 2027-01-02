import Foundation
import Security

/// The four Keychain calls, so that tests can stand in for the system.
struct Keychain: Sendable {
    /// Keychain attributes and search terms.
    typealias Item = [CFString: Any]

    /// Adds an item.
    let add: @Sendable (Item) -> OSStatus

    /// Changes the items a query matches.
    let update: @Sendable (Item, Item) -> OSStatus

    /// Deletes the items a query matches.
    let delete: @Sendable (Item) -> OSStatus

    /// Reads the item a query matches.
    let copy: @Sendable (Item) -> (OSStatus, Item?)

    /// The device's Keychain.
    static let system = Self(
        add: { SecItemAdd($0 as CFDictionary, nil) },
        update: { SecItemUpdate($0 as CFDictionary, $1 as CFDictionary) },
        delete: { SecItemDelete($0 as CFDictionary) },
        copy: { query in
            var result: CFTypeRef?
            let status = SecItemCopyMatching(query as CFDictionary, &result)
            return (status, result as? Item)
        }
    )
}
