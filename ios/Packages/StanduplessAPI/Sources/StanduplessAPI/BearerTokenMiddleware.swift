import Foundation
import HTTPTypes
import OpenAPIRuntime

/// Signs API requests with the access token and recovers once when the token has expired.
///
/// Only requests to the API's own origin are signed. Tokens are never logged or put in an error.
public struct BearerTokenMiddleware: ClientMiddleware {
    /// The only server that may receive the token.
    private let server: APIServer

    /// Where tokens come from.
    private let tokens: any AccessTokenSource

    /// Shares one refresh between requests that fail together.
    private let refresher: TokenRefresher

    /// Creates the middleware. Use one per session, so that every request shares its refreshes.
    ///
    /// - Parameters:
    ///   - server: The only server that may receive the token.
    ///   - tokens: Where tokens come from.
    public init(server: APIServer, tokens: any AccessTokenSource) {
        self.server = server
        self.tokens = tokens
        refresher = TokenRefresher(tokens: tokens)
    }

    /// Sends a request with the token, and sends it once more if the token was refused.
    ///
    /// - Parameters:
    ///   - request: The request to sign.
    ///   - body: The request's body.
    ///   - baseURL: The server the request goes to.
    ///   - operationID: The API operation being called.
    ///   - next: Sends the request.
    /// - Returns: The response, which is the original 401 when the session is over.
    /// - Throws: An error from the token source or from sending the request.
    public func intercept(
        _ request: HTTPRequest,
        body: HTTPBody?,
        baseURL: URL,
        operationID: String,
        next: @Sendable (HTTPRequest, HTTPBody?, URL) async throws -> (HTTPResponse, HTTPBody?)
    ) async throws -> (HTTPResponse, HTTPBody?) {
        guard server.hasSameOrigin(as: baseURL), let token = try await tokens.accessToken() else {
            return try await next(request, body, baseURL)
        }
        let (response, responseBody) = try await next(signed(request, with: token), body, baseURL)
        guard
            response.status == .unauthorized,
            body?.iterationBehavior != .single,
            let newToken = try await refresher.token(replacing: token)
        else {
            return (response, responseBody)
        }
        return try await next(signed(request, with: newToken), body, baseURL)
    }

    /// Adds the token to a copy of a request.
    ///
    /// - Parameters:
    ///   - request: The request to copy.
    ///   - token: The access token.
    /// - Returns: The signed copy.
    private func signed(_ request: HTTPRequest, with token: String) -> HTTPRequest {
        var request = request
        request.headerFields[.authorization] = "Bearer \(token)"
        return request
    }
}
