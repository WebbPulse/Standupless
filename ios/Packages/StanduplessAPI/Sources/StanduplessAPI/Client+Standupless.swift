import Foundation
import OpenAPIRuntime
import OpenAPIURLSession

extension Client {
    /// Creates a client that signs its requests and talks to one Standupless API.
    ///
    /// Use one per session, so that every request shares its token refreshes.
    ///
    /// - Parameters:
    ///   - server: The API to call, and the only server that receives the token.
    ///   - tokens: Where access tokens come from.
    ///   - transport: What sends the requests. Leave it out to use the network.
    public init(
        server: APIServer,
        tokens: any AccessTokenSource,
        transport: (any ClientTransport)? = nil
    ) {
        self.init(
            serverURL: server.baseURL,
            configuration: Configuration(dateTranscoder: APIDateTranscoder()),
            transport: transport ?? Self.networkTransport(server: server),
            middlewares: [BearerTokenMiddleware(server: server, tokens: tokens)]
        )
    }

    /// Makes the transport that a client uses when it gets no other.
    ///
    /// - Parameter server: The API to call, and the only server a redirect may lead to.
    /// - Returns: A transport that uses the network and keeps no cookies.
    public static func networkTransport(server: APIServer) -> any ClientTransport {
        URLSessionTransport(configuration: .init(session: .standupless(server: server)))
    }
}

extension URLSession {
    /// Creates a session that keeps no cookies and nothing on disk, and never leaves the API.
    ///
    /// - Parameters:
    ///   - server: The only server a redirect may lead to.
    ///   - configuration: The configuration to start from.
    /// - Returns: The session.
    static func standupless(
        server: APIServer,
        configuration: URLSessionConfiguration = .ephemeral
    ) -> URLSession {
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        return URLSession(
            configuration: configuration,
            delegate: RedirectGuard(server: server),
            delegateQueue: nil
        )
    }
}
