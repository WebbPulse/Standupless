/// Makes requests that were refused at the same time share one refresh.
///
/// The server revokes a session whose refresh token is used twice, so refreshes never overlap.
actor TokenRefresher {
    /// Where tokens come from.
    private let tokens: any AccessTokenSource

    /// The refresh under way, if there is one.
    private var current: Task<String?, any Error>?

    /// Creates a refresher.
    ///
    /// - Parameter tokens: Where tokens come from.
    init(tokens: any AccessTokenSource) {
        self.tokens = tokens
    }

    /// Finds a token to use in place of one the API refused.
    ///
    /// A request that was refused after another one already refreshed gets that newer token.
    /// Cancelling the caller does not cancel a refresh that others may be waiting for.
    ///
    /// - Parameter refused: The token the API refused.
    /// - Returns: A different token, or `nil` when the session is over.
    /// - Throws: The error from the token source when the refresh failed.
    func token(replacing refused: String) async throws -> String? {
        while let current {
            let token = try await current.value
            if token != refused {
                return token
            }
        }
        let refresh = Task<String?, any Error> {
            defer { current = nil }
            if let token = try await tokens.accessToken(), token != refused {
                return token
            }
            return try await tokens.refreshAccessToken()
        }
        current = refresh
        return try await refresh.value
    }
}
