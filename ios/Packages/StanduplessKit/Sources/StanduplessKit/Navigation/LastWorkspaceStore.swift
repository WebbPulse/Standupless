import Foundation

/// Remembers which workspace each account used last on this device.
///
/// It keeps identifiers only, and keeps them after a sign-out so that the same account comes back
/// to the same workspace.
@MainActor
struct LastWorkspaceStore {
    /// Where the identifiers are kept.
    let defaults: UserDefaults

    /// The workspace an account used last, or `nil` when it has not used any here.
    ///
    /// - Parameter accountID: The account.
    subscript(accountID: String) -> String? {
        get {
            defaults.string(forKey: "lastWorkspace.\(accountID)")
        }
        nonmutating set {
            defaults.set(newValue, forKey: "lastWorkspace.\(accountID)")
        }
    }
}
