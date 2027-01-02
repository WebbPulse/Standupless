import Foundation

/// A reason a build does not name a usable Standupless environment.
public enum AppEnvironmentError: Error, Equatable {
    /// The `Info.plist` has no value for a required key.
    case missingValue(key: String)

    /// The configured host is not a bare host name.
    case invalidHost(String)
}

extension AppEnvironmentError: LocalizedError {
    /// A sentence that names what is wrong with the build.
    public var errorDescription: String? {
        switch self {
        case .missingValue(let key):
            "The app's Info.plist has no value for \(key)."
        case .invalidHost(let host):
            "\"\(host)\" is not a valid host name."
        }
    }
}
