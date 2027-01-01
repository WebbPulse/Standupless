import Foundation
import StanduplessAPI

/// The Standupless environment a build is made for.
///
/// The values come from the build configuration through the app's `Info.plist`, so a
/// staging build can never be pointed at production by a setting at run time.
public struct AppEnvironment: Equatable, Sendable {
    /// The host the web app is served from, which universal links and passkeys also use.
    public let host: String

    /// The custom URL scheme that returns browser sign-in to this build.
    public let urlScheme: String

    /// The API this build calls.
    public let apiServer: APIServer

    /// Reads the environment from an `Info.plist` dictionary.
    ///
    /// - Parameter info: The bundle's information dictionary.
    /// - Throws: ``AppEnvironmentError`` when a value is missing or is not usable.
    public init(info: [String: Any]) throws(AppEnvironmentError) {
        let host = try Self.value(for: "StanduplessAppHost", in: info)
        guard let apiServer = APIServer(appHost: host) else {
            throw .invalidHost(host)
        }
        self.host = host
        self.apiServer = apiServer
        urlScheme = try Self.value(for: "StanduplessURLScheme", in: info)
    }

    /// Reads the environment from a bundle.
    ///
    /// - Parameter bundle: The app's own bundle.
    /// - Throws: ``AppEnvironmentError`` when a value is missing or is not usable.
    public init(bundle: Bundle) throws(AppEnvironmentError) {
        try self.init(info: bundle.infoDictionary ?? [:])
    }

    /// Reads one required, non-empty string.
    ///
    /// - Parameters:
    ///   - key: The `Info.plist` key.
    ///   - info: The bundle's information dictionary.
    /// - Returns: The value.
    /// - Throws: ``AppEnvironmentError/missingValue(key:)`` when it is absent or empty.
    private static func value(
        for key: String,
        in info: [String: Any]
    ) throws(AppEnvironmentError) -> String {
        guard let value = info[key] as? String, !value.isEmpty else {
            throw .missingValue(key: key)
        }
        return value
    }
}
