import Foundation
import StanduplessAPI

/// Shows a web page until it comes back to the app.
@MainActor
public protocol WebAuthenticator {
    /// Opens a page and waits for it to open an address of the app's own scheme.
    ///
    /// - Parameters:
    ///   - page: The page to open.
    ///   - scheme: The app's own scheme.
    /// - Returns: The address it came back with, or `nil` when the person closed the page.
    /// - Throws: An error when the page could not be shown.
    func open(_ page: URL, returningTo scheme: String) async throws -> URL?
}

/// Signs in through the web app's own sign-in page, with every way in that it offers.
@MainActor
public final class BrowserSignInFlow {
    /// Knows the page and redeems its code.
    private let api: BrowserSignInAPI

    /// Keeps the verifier while the page is open.
    private let verifiers: PendingVerifierStore

    /// Shows the page.
    private let web: any WebAuthenticator

    /// The attempt whose page is open.
    private var current: UUID?

    /// Creates the flow of one environment.
    ///
    /// - Parameters:
    ///   - environment: The environment to sign in to.
    ///   - web: Shows the page.
    ///   - send: What sends the requests. Leave it out to use the network.
    public convenience init(
        environment: AppEnvironment,
        web: any WebAuthenticator,
        send: SessionAPI.Send? = nil
    ) {
        self.init(
            api: BrowserSignInAPI(
                host: environment.host,
                scheme: environment.urlScheme,
                server: environment.apiServer,
                send: send
            ),
            verifiers: PendingVerifierStore(host: environment.host),
            web: web
        )
    }

    /// Creates the flow from its parts.
    ///
    /// - Parameters:
    ///   - api: Knows the page and redeems its code.
    ///   - verifiers: Keeps the verifier while the page is open.
    ///   - web: Shows the page.
    init(api: BrowserSignInAPI, verifiers: PendingVerifierStore, web: any WebAuthenticator) {
        self.api = api
        self.verifiers = verifiers
        self.web = web
    }

    /// Opens the page, and redeems the code it comes back with.
    ///
    /// - Returns: The tokens, or `nil` when the person closed the page.
    /// - Throws: ``SignInProblem``, `BrowserSignInError` or ``KeychainError`` when nobody was
    ///   signed in.
    public func signIn() async throws -> SignInTokens? {
        let key = ProofKey()
        let attempt = UUID()
        guard let page = api.page(challenge: key.challenge) else {
            throw SignInProblem.browserFailed
        }
        try verifiers.save(key.verifier, for: attempt)
        current = attempt
        let expiry = Task { [verifiers] in
            try await Task.sleep(for: .seconds(verifiers.lifetime))
            try verifiers.remove(attempt)
        }
        defer {
            expiry.cancel()
            try? verifiers.remove(attempt)
            if current == attempt {
                current = nil
            }
        }
        guard let callback = try await web.open(page, returningTo: api.scheme) else {
            return nil
        }
        guard let code = api.code(in: callback) else {
            throw SignInProblem.browserFailed
        }
        guard let verifier = try verifiers.take(attempt) else {
            throw SignInProblem.browserExpired
        }
        return try await api.redeem(code, verifier: verifier)
    }

    /// Removes a verifier that an earlier run of the app left behind.
    ///
    /// A page never outlives the app, so nothing can come back for it.
    public func discardLeftover() {
        if current == nil {
            try? verifiers.remove()
        }
    }
}
