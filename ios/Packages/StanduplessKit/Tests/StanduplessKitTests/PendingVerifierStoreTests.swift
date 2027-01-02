import Foundation
import Security
import StanduplessAPI
import Testing

import struct os.OSAllocatedUnfairLock

@testable import StanduplessKit

/// Covers how long a verifier lives and how often it can be used.
@Suite("Pending verifier store")
struct PendingVerifierStoreTests {
    /// The stand-in Keychain.
    private let fake = FakePendingKeychain()

    /// The time, in seconds.
    private let clock = OSAllocatedUnfairLock<TimeInterval>(initialState: 1_000)

    /// A verifier that is used twice could redeem a stolen code.
    @Test("Gives a verifier out once")
    func givesOnce() throws {
        let store = store()
        let attempt = UUID()
        try store.save(Secret("v1"), for: attempt)

        #expect(try store.take(attempt) == Secret("v1"))
        #expect(fake.items.isEmpty)
        #expect(try store.take(attempt) == nil)
    }

    /// Ten minutes is the limit, and a clock that was set back does not extend it.
    @Test(
        "Expires after ten minutes",
        arguments: [(0, true), (599, true), (600, false), (86_400, false), (-1, false)]
            as [(TimeInterval, Bool)]
    )
    func expires(age: TimeInterval, usable: Bool) throws {
        let store = store()
        let attempt = UUID()
        try store.save(Secret("v1"), for: attempt)
        clock.withLock { $0 += age }

        #expect(try store.take(attempt) == (usable ? Secret("v1") : nil))
        #expect(fake.items.isEmpty)
    }

    /// Only the latest page can still come back.
    @Test("Keeps one attempt at a time")
    func keepsLatest() throws {
        let store = store()
        let first = UUID()
        let second = UUID()
        try store.save(Secret("v1"), for: first)
        try store.save(Secret("v2"), for: second)

        #expect(fake.items.count == 1)
        #expect(try store.take(first) == nil)
        try store.remove(first)
        #expect(try store.take(second) == Secret("v2"))
    }

    /// Staging and production can be on the same phone.
    @Test("Keeps environments apart")
    func keepsEnvironmentsApart() throws {
        let attempt = UUID()
        try store().save(Secret("v1"), for: attempt)
        let staging = store(host: "staging.standupless.dev")

        try staging.remove()
        #expect(try staging.take(attempt) == nil)
        #expect(try store().take(attempt) == Secret("v1"))
    }

    /// A verifier that could not be removed could be used again.
    @Test("Does not give out a verifier it cannot remove")
    func needsRemoval() throws {
        let store = store()
        let attempt = UUID()
        try store.save(Secret("v1"), for: attempt)
        fake.failDeleting(with: errSecInteractionNotAllowed)

        #expect(throws: KeychainError(status: errSecInteractionNotAllowed)) {
            try store.take(attempt)
        }
    }

    /// Anything else could put the verifier in a backup or on another device.
    @Test("Stays on this device")
    func staysOnDevice() throws {
        try store().save(Secret("v1"), for: UUID())

        let item = try #require(fake.items.first)
        #expect(
            item[kSecAttrAccessible] as? String
                == kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String
        )
        #expect(item[kSecAttrSynchronizable] as? Bool == false)
        #expect(item[kSecUseDataProtectionKeychain] as? Bool == true)
    }

    /// Makes the store of an environment.
    ///
    /// - Parameter host: The environment's host.
    /// - Returns: The store.
    private func store(host: String = "standupless.dev") -> PendingVerifierStore {
        PendingVerifierStore(host: host, keychain: fake.keychain) { [clock] in
            Date(timeIntervalSinceReferenceDate: clock.withLock { $0 })
        }
    }
}
