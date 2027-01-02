import Foundation
import Security
import StanduplessAPI

/// Keeps the verifier of the browser sign-in under way, in the Keychain on this device only.
///
/// There is one at a time. It can be taken once, and only for a short while.
struct PendingVerifierStore: Sendable {
    /// How long a verifier can be used, in seconds.
    let lifetime: TimeInterval

    /// Tells our item from others, and one environment from another.
    private let service: String

    /// The Keychain to use.
    private let keychain: Keychain

    /// Tells the time.
    private let now: @Sendable () -> Date

    /// Creates the store for one environment.
    ///
    /// - Parameters:
    ///   - host: The environment's host.
    ///   - keychain: The Keychain to use.
    ///   - lifetime: How long a verifier can be used, in seconds.
    ///   - now: Tells the time.
    init(
        host: String,
        keychain: Keychain = .system,
        lifetime: TimeInterval = 600,
        now: @escaping @Sendable () -> Date = { Date() }
    ) {
        service = "browser-sign-in.\(host)"
        self.keychain = keychain
        self.lifetime = lifetime
        self.now = now
    }

    /// Saves the verifier of a new attempt in place of any earlier one.
    ///
    /// - Parameters:
    ///   - verifier: The verifier.
    ///   - attempt: The attempt it belongs to.
    /// - Throws: ``KeychainError`` when it could not be saved.
    func save(_ verifier: Secret, for attempt: UUID) throws {
        try remove()
        let pending = Pending(verifier: verifier.value, started: now())
        var item = query(for: attempt)
        item[kSecValueData] = try JSONEncoder().encode(pending)
        item[kSecAttrAccessible] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        try check(keychain.add(item))
    }

    /// Takes an attempt's verifier, which removes it whatever happens next.
    ///
    /// - Parameter attempt: The attempt.
    /// - Returns: The verifier, or `nil` when it expired, was taken or is another attempt's.
    /// - Throws: ``KeychainError`` when it could not be read, or might be left behind.
    func take(_ attempt: UUID) throws -> Secret? {
        var query = query(for: attempt)
        query[kSecMatchLimit] = kSecMatchLimitOne
        query[kSecReturnAttributes] = true
        query[kSecReturnData] = true
        let (status, item) = keychain.copy(query)
        if status == errSecItemNotFound {
            return nil
        }
        try check(status)
        try remove(attempt)
        guard
            let data = item?[kSecValueData] as? Data,
            let pending = try? JSONDecoder().decode(Pending.self, from: data),
            (0..<lifetime).contains(now().timeIntervalSince(pending.started))
        else {
            return nil
        }
        return Secret(pending.verifier)
    }

    /// Removes a verifier, if there is one.
    ///
    /// - Parameter attempt: The attempt it belongs to, or `nil` for any.
    /// - Throws: ``KeychainError`` when something may be left.
    func remove(_ attempt: UUID? = nil) throws {
        let status = keychain.delete(query(for: attempt))
        if status != errSecItemNotFound {
            try check(status)
        }
    }

    /// Builds the query that matches our item.
    ///
    /// - Parameter attempt: The attempt to match, or `nil` for any.
    /// - Returns: The query.
    private func query(for attempt: UUID?) -> Keychain.Item {
        var query: Keychain.Item = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: service,
            kSecAttrSynchronizable: false,
            kSecUseDataProtectionKeychain: true,
        ]
        if let attempt {
            query[kSecAttrAccount] = attempt.uuidString
        }
        return query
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

    /// What is stored.
    private struct Pending: Codable {
        /// The verifier.
        let verifier: String

        /// When the attempt began.
        let started: Date
    }
}
