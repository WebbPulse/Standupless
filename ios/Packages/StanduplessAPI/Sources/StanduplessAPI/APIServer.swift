import Foundation

/// The Standupless API that serves one web app host.
public struct APIServer: Equatable, Sendable {
    /// The root every API path is resolved against.
    public let baseURL: URL

    /// Creates the API server for a web app host, or `nil` when it is not a bare host name.
    ///
    /// - Parameter appHost: The host the web app is served from, such as `standupless.dev`.
    public init?(appHost: String) {
        guard
            let url = URL(string: "https://api.\(appHost)"),
            !appHost.isEmpty,
            url.host() == "api.\(appHost)"
        else {
            return nil
        }
        baseURL = url
    }
}
