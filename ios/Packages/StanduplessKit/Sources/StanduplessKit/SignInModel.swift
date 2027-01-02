import Observation
import StanduplessAPI

/// Signs in through the browser and answers the tokens, or `nil` when the person closed it.
///
/// ``BrowserSignInFlow`` does this. Without one, the sign-in screen has no button for it.
public typealias BrowserSignIn = @MainActor @Sendable () async throws -> SignInTokens?

/// Why somebody is still on the sign-in screen after trying.
public enum SignInProblem: Error, Equatable {
    /// The server could not be reached.
    case offline

    /// The server was reached and could not answer now.
    case serverBusy

    /// The passkey could not be used, or the server did not accept it.
    case passkeyNotAccepted

    /// The server wants a second proof, which only the browser can give.
    case secondFactorNeeded

    /// The browser sign-in did not finish.
    case browserFailed

    /// The browser sign-in took too long, or its code was already used.
    case browserExpired

    /// The sign-in worked, and the device could not save it.
    case notSaved
}

/// What the sign-in screen does.
@MainActor
@Observable
public final class SignInModel {
    /// Whether a sign-in is under way.
    public private(set) var isWorking = false

    /// Why the last try did not work. Closing a sheet is not a problem.
    public private(set) var problem: SignInProblem?

    /// The web app's host, where somebody can add a passkey.
    public var host: String {
        passkeys.host
    }

    /// Whether the browser can be offered as another way in.
    public var offersBrowser: Bool {
        browser != nil
    }

    /// Calls the passkey routes.
    private let passkeys: PasskeyAPI

    /// What a new session runs on.
    private let services: SessionServices

    /// Signs in through the browser, if the app can.
    private let browser: BrowserSignIn?

    /// The tokens of a sign-in that could not be saved yet.
    private var unsaved: SignInTokens?

    /// Creates the model.
    ///
    /// - Parameters:
    ///   - services: What a new session runs on.
    ///   - browser: Signs in through the browser. Leave it out while the app cannot.
    public convenience init(services: SessionServices, browser: BrowserSignIn? = nil) {
        self.init(
            services: services,
            passkeys: PasskeyAPI(server: services.api.server, send: services.api.send),
            browser: browser
        )
    }

    /// Creates the model with its own way to call the passkey routes.
    ///
    /// - Parameters:
    ///   - services: What a new session runs on.
    ///   - passkeys: Calls the passkey routes.
    ///   - browser: Signs in through the browser, if the app can.
    init(services: SessionServices, passkeys: PasskeyAPI, browser: BrowserSignIn?) {
        self.services = services
        self.passkeys = passkeys
        self.browser = browser
    }

    /// Signs in with a passkey.
    ///
    /// - Parameter authorizer: Asks the person for the passkey.
    /// - Returns: The new session, or `nil` when there is none. ``problem`` says why, unless the
    ///   person closed the request.
    public func signInWithPasskey(
        _ authorizer: some PasskeyAuthorizer
    ) async -> SignedInSession? {
        await attempt { [passkeys] in
            let challenge = try await passkeys.challenge()
            let assertion: PasskeyAssertion?
            do {
                assertion = try await authorizer.answer(challenge)
            } catch {
                throw SignInProblem.passkeyNotAccepted
            }
            guard let assertion else {
                return nil
            }
            return try await passkeys.signIn(with: assertion, for: challenge)
        }
    }

    /// Signs in through the browser. It does nothing while the app cannot.
    ///
    /// - Returns: The new session, or `nil` as for ``signInWithPasskey(_:)``.
    public func signInWithBrowser() async -> SignedInSession? {
        guard let browser else {
            return nil
        }
        return await attempt(browser)
    }

    /// Tries again to save a sign-in after ``SignInProblem/notSaved``, without signing in again.
    ///
    /// - Returns: The new session, or `nil` when it still could not be saved.
    public func saveAgain() -> SignedInSession? {
        guard let unsaved else {
            return nil
        }
        return start(unsaved)
    }

    /// Runs one sign-in at a time and keeps the reason when it fails.
    ///
    /// - Parameter signIn: Signs in and answers the tokens, or `nil` when the person stopped.
    /// - Returns: The new session, if there is one.
    private func attempt(_ signIn: BrowserSignIn) async -> SignedInSession? {
        guard !isWorking else {
            return nil
        }
        isWorking = true
        defer { isWorking = false }
        problem = nil
        unsaved = nil
        do {
            guard let tokens = try await signIn() else {
                return nil
            }
            return start(tokens)
        } catch {
            problem = Self.problem(for: error)
            return nil
        }
    }

    /// Starts a session, or keeps its tokens for another try.
    ///
    /// - Parameter tokens: The tokens of the sign-in.
    /// - Returns: The session, or `nil` when it could not be saved.
    private func start(_ tokens: SignInTokens) -> SignedInSession? {
        do {
            let session = try SignedInSession.start(
                refreshToken: tokens.refreshToken,
                accessToken: tokens.accessToken,
                services: services
            )
            unsaved = nil
            problem = nil
            return session
        } catch {
            unsaved = tokens
            problem = .notSaved
            return nil
        }
    }

    /// Sorts an error by what the person can do about it.
    ///
    /// - Parameter error: The error of a sign-in.
    /// - Returns: The problem to show.
    private static func problem(for error: any Error) -> SignInProblem {
        switch error {
        case let problem as SignInProblem:
            problem
        case PasskeyError.noAnswer:
            .offline
        case PasskeyError.refused(status: 429), PasskeyError.refused(status: 500...),
            PasskeyError.unusableAnswer:
            .serverBusy
        case PasskeyError.secondFactorNeeded:
            .secondFactorNeeded
        case is PasskeyError:
            .passkeyNotAccepted
        case BrowserSignInError.noAnswer:
            .offline
        case BrowserSignInError.codeNotAccepted:
            .browserExpired
        case BrowserSignInError.refused(status: 429), BrowserSignInError.refused(status: 500...),
            BrowserSignInError.unusableAnswer:
            .serverBusy
        default:
            .browserFailed
        }
    }
}
