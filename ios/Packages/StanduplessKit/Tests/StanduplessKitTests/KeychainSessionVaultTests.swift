import Foundation
import Security
import StanduplessAPI
import Testing

import struct os.OSAllocatedUnfairLock

@testable import StanduplessKit

/// Covers what the vault asks of the Keychain. The Keychain itself is a stand-in here.
@Suite("Keychain session vault")
struct KeychainSessionVaultTests {
    /// The items in the stand-in Keychain.
    private let items = ItemBox()

    /// Makes the vault of an environment.
    ///
    /// - Parameter host: The environment's host.
    /// - Returns: The vault.
    /// - Throws: An error when the environment is not valid.
    private func vault(host: String = "standupless.dev") throws -> KeychainSessionVault {
        let environment = try AppEnvironment(info: [
            "StanduplessAppHost": host, "StanduplessURLScheme": "standupless",
        ])
        return KeychainSessionVault(environment: environment, keychain: items.keychain)
    }

    /// Makes a session.
    ///
    /// - Parameter value: The refresh token's value.
    /// - Returns: The session.
    /// - Throws: An error when the value is not valid.
    private func session(_ value: String) throws -> StoredSession {
        StoredSession(refreshToken: try #require(RefreshToken(cookie: "wp_refresh=\(value)")))
    }

    /// Anything else could put the token in a backup or on another device.
    @Test("Stores the session for this device only and never syncs it")
    func staysOnDevice() throws {
        try vault().replace(with: session("r1"))

        let item = try #require(items.all.first)
        #expect(
            item[kSecAttrAccessible] as? String
                == kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String
        )
        #expect(item[kSecAttrSynchronizable] as? Bool == false)
        #expect(item[kSecUseDataProtectionKeychain] as? Bool == true)
        #expect(item[kSecClass] as? String == kSecClassGenericPassword as String)
    }

    /// What is saved comes back, until it is removed.
    @Test("Saves, reads, updates and removes the session")
    func keepsSession() throws {
        let vault = try vault()
        #expect(try vault.load() == nil)
        var session = try session("r1")

        try vault.replace(with: session)
        #expect(try vault.load() == session)

        session.refreshToken = try self.session("r2").refreshToken
        try vault.update(session)
        #expect(try vault.load() == session)

        try vault.remove(session.id)
        #expect(try vault.load() == nil)
        try vault.remove(session.id)
    }

    /// An earlier session can neither overwrite nor remove the one that replaced it.
    @Test("Protects the newest sign-in from an earlier one")
    func protectsNewest() throws {
        let vault = try vault()
        let first = try session("r1")
        let second = try session("r2")
        try vault.replace(with: first)
        try vault.replace(with: second)

        #expect(throws: KeychainError(status: errSecItemNotFound)) { try vault.update(first) }
        try vault.remove(first.id)

        #expect(items.all.count == 1)
        #expect(try vault.load() == second)
    }

    /// A staging session is never sent to production.
    @Test("Keeps environments apart")
    func separatesEnvironments() throws {
        try vault().replace(with: session("r1"))

        #expect(try vault(host: "staging.standupless.dev").load() == nil)
    }

    /// Before the first unlock the Keychain cannot be read, which is not being signed out.
    @Test("Fails when the Keychain is locked")
    func failsWhenLocked() throws {
        items.fail(with: errSecInteractionNotAllowed)

        #expect(throws: KeychainError(status: errSecInteractionNotAllowed)) {
            try vault().load()
        }
        #expect(throws: KeychainError(status: errSecInteractionNotAllowed)) {
            try vault().replace(with: session("r1"))
        }
    }
}

/// A Keychain in memory that matches items by class, service and account.
private final class ItemBox: Sendable {
    /// The items, and the status to fail with.
    private let state = OSAllocatedUnfairLock<(items: [Keychain.Item], failure: OSStatus?)>(
        uncheckedState: ([], nil)
    )

    /// Every item.
    var all: [Keychain.Item] {
        state.withLockUnchecked { $0.items }
    }

    /// Makes every call fail.
    ///
    /// - Parameter status: The status to fail with.
    func fail(with status: OSStatus) {
        state.withLock { $0.failure = status }
    }

    /// The calls that work on these items.
    var keychain: Keychain {
        Keychain(
            add: { item in
                self.change { items in
                    items.append(item)
                    return errSecSuccess
                }
            },
            update: { query, changes in
                self.change { items in
                    guard let index = items.firstIndex(where: { Self.matches($0, query) }) else {
                        return errSecItemNotFound
                    }
                    items[index].merge(changes) { $1 }
                    return errSecSuccess
                }
            },
            delete: { query in
                self.change { items in
                    let count = items.count
                    items.removeAll { Self.matches($0, query) }
                    return items.count < count ? errSecSuccess : errSecItemNotFound
                }
            },
            copy: { query in
                let item = self.all.first { Self.matches($0, query) }
                let status = self.change { _ in item == nil ? errSecItemNotFound : errSecSuccess }
                return (status, item)
            }
        )
    }

    /// Works on the items, or fails.
    ///
    /// - Parameter body: The work.
    /// - Returns: The status.
    private func change(_ body: (inout [Keychain.Item]) -> OSStatus) -> OSStatus {
        state.withLockUnchecked { $0.failure ?? body(&$0.items) }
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
