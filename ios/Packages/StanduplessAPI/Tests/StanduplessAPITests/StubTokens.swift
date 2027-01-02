import StanduplessAPI

/// Hands out tokens from memory and counts the refreshes.
actor StubTokens: AccessTokenSource {
    /// The token to hand out now.
    private var current: String?

    /// How many refreshes were asked for.
    private(set) var refreshCount = 0

    /// Produces the next token, or `nil` when the session is over.
    private let refresh: @Sendable () async throws -> String?

    /// Creates a token source.
    ///
    /// - Parameters:
    ///   - current: The token to start with.
    ///   - refresh: Produces the next token.
    init(current: String?, refresh: @escaping @Sendable () async throws -> String? = { nil }) {
        self.current = current
        self.refresh = refresh
    }

    /// Answers the current token.
    func accessToken() -> String? {
        current
    }

    /// Counts a refresh and moves to the next token.
    func refreshAccessToken() async throws -> String? {
        refreshCount += 1
        current = try await refresh()
        return current
    }

    /// Replaces the token without a refresh, as another request's refresh would.
    ///
    /// - Parameter token: The new token.
    func replace(with token: String) {
        current = token
    }
}
