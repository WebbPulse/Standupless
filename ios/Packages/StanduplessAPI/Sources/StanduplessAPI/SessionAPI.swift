import Foundation

/// Calls the sign-in service's routes that keep a session going and end it.
///
/// Those routes are not in the API schema, so the generated client does not have them.
public struct SessionAPI: Sendable {
    /// Sends a request and answers the response with its body.
    public typealias Send = @Sendable (URLRequest) async throws -> (Data, URLResponse)

    /// The error codes with which the server says that a session is over.
    ///
    /// Any other 401, such as one from a gateway or one about an old build, is not about the
    /// session.
    private static let endedCodes: Set<String> = [
        "NO_SESSION", "ACCOUNT_DELETED", "ACCOUNT_DISABLED", "ACCOUNT_IS_AGENT",
    ]

    /// The server to call, and the only one that receives the refresh token.
    public let server: APIServer

    /// Sends the requests. Sign-in sends its own through it too.
    public let send: Send

    /// Creates the caller.
    ///
    /// - Parameters:
    ///   - server: The server to call.
    ///   - send: What sends the requests. Leave it out to use the network.
    public init(server: APIServer, send: Send? = nil) {
        self.server = server
        if let send {
            self.send = send
        } else {
            let session = URLSession.standupless(server: server)
            self.send = { try await session.data(for: $0) }
        }
    }

    /// Trades a refresh token for new tokens. The server accepts each one only once.
    ///
    /// - Parameters:
    ///   - token: The session's refresh token.
    ///   - timeout: How many seconds to wait for an answer.
    /// - Returns: The new tokens, or that the session is over.
    /// - Throws: ``RefreshError`` when the answer does not say either.
    public func refresh(
        _ token: RefreshToken,
        timeout: TimeInterval
    ) async throws(RefreshError) -> RefreshAnswer {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await send(
                request("/api/auth/refresh?v=2", token: token, timeout: timeout)
            )
        } catch {
            throw .noAnswer((error as? URLError)?.code ?? .unknown)
        }
        guard let response = response as? HTTPURLResponse else {
            throw .unusableAnswer
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let body = try? decoder.decode(Body.self, from: data)
        switch response.statusCode {
        case 200:
            guard
                let accessToken = body?.accessToken, !accessToken.isEmpty,
                let refreshToken = RefreshToken(response: response)
            else {
                throw .unusableAnswer
            }
            return .renewed(accessToken: Secret(accessToken), refreshToken: refreshToken)
        case 401 where Self.endedCodes.contains(body?.errorCode ?? ""):
            return .ended
        case 500...:
            throw .serverFailure(status: response.statusCode)
        default:
            throw .refused(status: response.statusCode)
        }
    }

    /// Asks the server to end a session. A token that is already used still ends its session.
    ///
    /// - Parameter token: A refresh token of the session.
    public func signOut(_ token: RefreshToken) async {
        _ = try? await send(request("/api/auth/logout", token: token, timeout: 30))
    }

    /// Builds a request that carries the refresh token.
    ///
    /// - Parameters:
    ///   - path: The path and query to call.
    ///   - token: The refresh token to send.
    ///   - timeout: How many seconds to wait for an answer.
    /// - Returns: The request.
    private func request(
        _ path: String,
        token: RefreshToken,
        timeout: TimeInterval
    ) -> URLRequest {
        let url = URL(string: path, relativeTo: server.baseURL)?.absoluteURL ?? server.baseURL
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = "POST"
        request.setValue(token.cookie.value, forHTTPHeaderField: "Cookie")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        return request
    }

    /// The parts of an answer that are read. It is decoded and dropped, never described.
    private struct Body: Decodable {
        /// The new access token, when the refresh succeeded.
        let accessToken: String?

        /// The reason, when it was refused.
        let errorCode: String?
    }
}
