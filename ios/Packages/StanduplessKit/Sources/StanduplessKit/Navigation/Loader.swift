import Foundation
import Observation

/// Loads one value and remembers how that went.
///
/// A failed reload keeps the value it already had.
@MainActor
@Observable
public final class Loader<Value: Sendable> {
    /// The newest value, or `nil` before the first one arrived.
    public private(set) var value: Value?

    /// Why the latest load failed, or `nil` when it did not.
    public private(set) var failure: LoadFailure?

    /// Gets the value.
    @ObservationIgnored private let fetch: @Sendable () async throws -> Value

    /// The load under way, if there is one.
    @ObservationIgnored private var current: Task<Void, Never>?

    /// Creates a loader that has loaded nothing yet.
    ///
    /// - Parameter fetch: Gets the value.
    init(fetch: @escaping @Sendable () async throws -> Value) {
        self.fetch = fetch
    }

    /// Loads the value, or joins the load that is already under way.
    ///
    /// A caller that is cancelled does not cancel the load, so a view that goes away and comes
    /// back never finds it broken off.
    public func load() async {
        if let current {
            return await current.value
        }
        let task = Task {
            defer { current = nil }
            do {
                value = try await fetch()
                failure = nil
            } catch {
                failure = LoadFailure(error)
            }
        }
        current = task
        await task.value
    }
}
