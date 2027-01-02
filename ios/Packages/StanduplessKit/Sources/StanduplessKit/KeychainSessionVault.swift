import Foundation
import Security
import StanduplessAPI

/// Keeps the session in the Keychain, on this device only.
///
/// It can be read once the device was unlocked after a restart, so that a push can wake the app.
/// It is never synced, and a backup restored to another device does not bring it along.
public struct KeychainSessionVault: SessionVault {
    /// Tells our items from others, and one environment from another.
    private let service: String

    /// The Keychain to use.
    private let keychain: Keychain

    /// Creates the vault for one environment.
    ///
    /// - Parameter environment: The environment the sessions belong to.
    public init(environment: AppEnvironment) {
        self.init(environment: environment, keychain: .system)
    }

    /// Creates the vault on a given Keychain.
    ///
    /// - Parameters:
    ///   - environment: The environment the sessions belong to.
    ///   - keychain: The Keychain to use.
    init(environment: AppEnvironment, keychain: Keychain) {
        service = "session.\(environment.host)"
        self.keychain = keychain
    }

    /// Reads the session.
    public func load() throws -> StoredSession? {
        var query = query()
        query[kSecMatchLimit] = kSecMatchLimitOne
        query[kSecReturnAttributes] = true
        query[kSecReturnData] = true
        let (status, item) = keychain.copy(query)
        if status == errSecItemNotFound {
            return nil
        }
        try check(status)
        guard
            let id = (item?[kSecAttrAccount] as? String).flatMap(UUID.init(uuidString:)),
            let data = item?[kSecValueData] as? Data,
            let cookie = String(bytes: data, encoding: .utf8),
            let token = RefreshToken(cookie: cookie)
        else {
            throw KeychainError(status: errSecDecode)
        }
        return StoredSession(id: id, refreshToken: token)
    }

    /// Saves a new sign-in and removes any earlier one.
    public func replace(with session: StoredSession) throws {
        try remove(matching: query())
        var item = query(for: session.id)
        item[kSecValueData] = data(of: session)
        item[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        try check(keychain.add(item))
    }

    /// Saves a session's new token, if that session is still the stored one.
    public func update(_ session: StoredSession) throws {
        try check(keychain.update(query(for: session.id), [kSecValueData: data(of: session)]))
    }

    /// Removes one session and leaves any other alone.
    public func remove(_ id: UUID) throws {
        try remove(matching: query(for: id))
    }

    /// Removes what a query matches, which may be nothing.
    ///
    /// - Parameter query: What to remove.
    /// - Throws: ``KeychainError`` when something may be left.
    private func remove(matching query: [CFString: Any]) throws {
        let status = keychain.delete(query)
        if status != errSecItemNotFound {
            try check(status)
        }
    }

    /// Builds the query that matches our items.
    ///
    /// - Parameter id: The session to match, or `nil` for any.
    /// - Returns: The query.
    private func query(for id: UUID? = nil) -> [CFString: Any] {
        var query: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: service,
            kSecAttrSynchronizable: false,
            kSecUseDataProtectionKeychain: true,
        ]
        if let id {
            query[kSecAttrAccount] = id.uuidString
        }
        return query
    }

    /// Encodes a session's token for storage.
    ///
    /// - Parameter session: The session.
    /// - Returns: The bytes to store.
    private func data(of session: StoredSession) -> Data {
        Data(session.refreshToken.cookie.value.utf8)
    }

    /// Turns a failed status into an error.
    ///
    /// - Parameter status: What the Keychain answered.
    /// - Throws: ``KeychainError`` unless it succeeded.
    private func check(_ status: OSStatus) throws {
        guard status == errSecSuccess else {
            throw KeychainError(status: status)
        }
    }
}

/// A Keychain call that failed. It holds the status only, never the item.
public struct KeychainError: Error, Equatable {
    /// What the Keychain answered.
    public let status: OSStatus

    /// Creates the error.
    ///
    /// - Parameter status: What the Keychain answered.
    public init(status: OSStatus) {
        self.status = status
    }
}
