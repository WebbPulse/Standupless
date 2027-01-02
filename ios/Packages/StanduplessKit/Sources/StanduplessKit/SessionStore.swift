import Foundation
import OSLog
import StanduplessAPI

/// Holds the tokens of one signed-in session, from sign-in until it is over.
///
/// It belongs to one sign-in for good. Once that is over it answers `nil` for ever, so a request
/// that is still under way can never pick up the next account's token. Make only one store for a
/// session: it is what keeps refreshes from overlapping, however many clients share it.
public actor SessionStore: AccessTokenSource {
    /// How long the first try of a refresh waits. The server repeats its answer to a used token
    /// for ten seconds, so the second try has to start well within that.
    private static let firstTryTimeout: TimeInterval = 5

    /// How long the second try waits, which is as long as the server may take.
    private static let secondTryTimeout: TimeInterval = 30

    /// Reports failures, without tokens.
    private static let logger = Logger(subsystem: "dev.standupless.app", category: "session")

    /// Refreshes and ends the session on the server.
    private let api: SessionAPI

    /// Where the session is kept between launches.
    private let vault: any SessionVault

    /// Called once when the session is over.
    private let onEnd: SessionServices.EndHandler

    /// The session with its newest refresh token.
    private var session: StoredSession

    /// The newest access token, which is only ever in memory.
    private var access: Secret?

    /// Whether the newest refresh token still has to be saved.
    private var needsSaving = false

    /// Whether the session is over for the app.
    private var isOver = false

    /// The refresh under way, if there is one.
    private var refresh: Task<Secret?, any Error>?

    /// Creates the store of one session.
    ///
    /// - Parameters:
    ///   - session: The session, which is already in the vault.
    ///   - accessToken: The access token that came with the sign-in, if it just happened.
    ///   - api: Refreshes and ends the session on the server.
    ///   - vault: Where the session is kept between launches.
    ///   - onEnd: Called once when the session is over.
    init(
        session: StoredSession,
        accessToken: Secret?,
        api: SessionAPI,
        vault: any SessionVault,
        onEnd: @escaping SessionServices.EndHandler
    ) {
        self.session = session
        access = accessToken
        self.api = api
        self.vault = vault
        self.onEnd = onEnd
    }

    /// Reads the access token, and gets the first one after a launch.
    ///
    /// - Returns: The token, or `nil` when the session is over.
    /// - Throws: ``RefreshError`` when there is no token yet and none could be fetched.
    public func accessToken() async throws -> String? {
        guard !isOver else {
            return nil
        }
        saveIfNeeded()
        if let access {
            return access.value
        }
        return try await refreshAccessToken()
    }

    /// Gets a new access token, or joins the refresh that is already under way.
    ///
    /// - Returns: The new token, or `nil` when the session is over.
    /// - Throws: ``RefreshError`` when the server could not say. The session then goes on.
    public func refreshAccessToken() async throws -> String? {
        guard !isOver else {
            return nil
        }
        let token = try await renew()
        return isOver ? nil : token?.value
    }

    /// Signs out. The session is over for the app at once, whatever the network does.
    ///
    /// - Parameters:
    ///   - limit: The longest to wait for the server. Telling it goes on after that.
    ///   - farewell: The last calls to make with the session, such as stopping push. It gets the
    ///     only token source that still works.
    /// - Throws: The vault's error when the session may still be stored. All else is done by then.
    func signOut(
        limit: Duration = .milliseconds(1500),
        farewell: @escaping @Sendable (any AccessTokenSource) async -> Void
    ) async throws {
        guard !isOver else {
            return
        }
        isOver = true
        let removal = Result { try vault.remove(session.id) }
        await onEnd(session.id)
        let goodbye = Task {
            let lastCalls = Task { await farewell(FarewellTokens(store: self)) }
            await Self.wait(for: lastCalls, atMost: limit)
            lastCalls.cancel()
            await endOnServer()
        }
        await Self.wait(for: goodbye, atMost: limit)
        try removal.get()
    }

    /// Ends the session on the server, including a token that a refresh is fetching meanwhile.
    private func endOnServer() async {
        await api.signOut(session.refreshToken)
        if let refresh {
            _ = try? await refresh.value
            await api.signOut(session.refreshToken)
        }
    }

    /// Reads the access token for the last calls of a session that is being signed out.
    ///
    /// - Returns: The token, or `nil` when the server ended the session.
    /// - Throws: ``RefreshError`` when there is none and none could be fetched.
    fileprivate func farewellToken() async throws -> String? {
        if let access {
            return access.value
        }
        return try await renew()?.value
    }

    /// Gets a new access token for the last calls of a session that is being signed out.
    ///
    /// - Returns: The token, or `nil` when the server ended the session.
    /// - Throws: ``RefreshError`` when the server could not say.
    fileprivate func renewFarewellToken() async throws -> String? {
        try await renew()?.value
    }

    /// Refreshes, unless a refresh is under way already: then it waits for that one.
    ///
    /// A caller that is cancelled does not cancel the refresh, whose answer must not be lost.
    ///
    /// - Returns: The new access token, or `nil` when the server ended the session.
    /// - Throws: ``RefreshError`` when the server could not say.
    private func renew() async throws -> Secret? {
        if let refresh {
            return try await refresh.value
        }
        let task = Task<Secret?, any Error> {
            defer { refresh = nil }
            return try await adopt(askTwice())
        }
        refresh = task
        return try await task.value
    }

    /// Asks the server for new tokens, and asks again at once if the answer was lost.
    ///
    /// The same token is sent again on purpose. If the server had used it, it repeats its answer
    /// for ten seconds. If it had not, the token is still good. Later than that, sending it is
    /// still the only way to find out, and it can only end a session that was already lost.
    ///
    /// - Returns: What the server said.
    /// - Throws: ``RefreshError`` when the second answer was lost too, or the request was refused.
    private func askTwice() async throws(RefreshError) -> RefreshAnswer {
        do {
            return try await api.refresh(session.refreshToken, timeout: Self.firstTryTimeout)
        } catch  where error.mayHaveUsedToken {
            return try await api.refresh(session.refreshToken, timeout: Self.secondTryTimeout)
        }
    }

    /// Takes over what the server said. The new refresh token is saved before anything uses the
    /// access token.
    ///
    /// - Parameter answer: What the server said.
    /// - Returns: The new access token, or `nil` when the session is over.
    private func adopt(_ answer: RefreshAnswer) async -> Secret? {
        switch answer {
        case .renewed(let accessToken, let refreshToken):
            session.refreshToken = refreshToken
            access = accessToken
            needsSaving = true
            saveIfNeeded()
            return accessToken
        case .ended:
            access = nil
            await end()
            return nil
        }
    }

    /// Ends the session because the server did.
    private func end() async {
        guard !isOver else {
            return
        }
        isOver = true
        do {
            try vault.remove(session.id)
        } catch {
            Self.report("remove", error)
        }
        await onEnd(session.id)
    }

    /// Saves the newest refresh token. After a failure the session goes on from memory, and the
    /// next call tries again.
    private func saveIfNeeded() {
        guard needsSaving, !isOver else {
            return
        }
        do {
            try vault.update(session)
            needsSaving = false
        } catch {
            Self.report("save", error)
        }
    }

    /// Logs a vault failure by its status alone.
    ///
    /// - Parameters:
    ///   - action: What was being done.
    ///   - error: The vault's error.
    private static func report(_ action: StaticString, _ error: any Error) {
        let status = (error as? KeychainError)?.status ?? 0
        logger.error("Could not \(action, privacy: .public) the session, status \(status)")
    }

    /// Waits for a task, but not for ever. The task goes on when the time is up.
    ///
    /// - Parameters:
    ///   - task: The task.
    ///   - limit: The longest to wait.
    private static func wait(for task: Task<Void, Never>, atMost limit: Duration) async {
        let (done, signal) = AsyncStream<Never>.makeStream()
        let timer = Task {
            try? await Task.sleep(for: limit)
            signal.finish()
        }
        Task {
            await task.value
            signal.finish()
        }
        for await _ in done {}
        timer.cancel()
    }
}

/// Lets the last calls of a sign-out use the session that the app can no longer use.
private struct FarewellTokens: AccessTokenSource {
    /// The store of the session.
    let store: SessionStore

    /// Reads the access token.
    func accessToken() async throws -> String? {
        try await store.farewellToken()
    }

    /// Gets a new access token.
    func refreshAccessToken() async throws -> String? {
        try await store.renewFarewellToken()
    }
}
