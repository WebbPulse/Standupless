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

    /// Says whether a URL has the API's exact scheme, host and port.
    ///
    /// - Parameter url: The URL to compare.
    /// - Returns: `true` when a request to it goes to this API.
    func hasSameOrigin(as url: URL) -> Bool {
        url.scheme?.lowercased() == baseURL.scheme
            && url.host()?.lowercased() == baseURL.host()?.lowercased()
            && (url.port ?? 443) == (baseURL.port ?? 443)
    }
}
