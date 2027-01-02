/// Supplies the access token that API requests carry.
///
/// The session store conforms to this. Conforming types must never log a token.
public protocol AccessTokenSource: Sendable {
    /// Reads the access token to send now.
    ///
    /// - Returns: The token, or `nil` when nobody is signed in.
    /// - Throws: An error when the token cannot be read.
    func accessToken() async throws -> String?

    /// Trades the session for a new access token after the API refused the current one.
    ///
    /// ``BearerTokenMiddleware`` never makes two of these calls at once. By the time this returns,
    /// ``accessToken()`` must answer the new token.
    ///
    /// - Returns: The new token, or `nil` when the session is over.
    /// - Throws: An error when the session could not be refreshed, such as when offline.
    func refreshAccessToken() async throws -> String?
}
