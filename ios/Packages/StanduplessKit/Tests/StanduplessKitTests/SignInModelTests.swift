import AuthenticationServices
import Foundation
import StanduplessAPI
import Testing

@testable import StanduplessKit

import struct os.OSAllocatedUnfairLock

/// An answer that signs nobody in, and what the person is told.
struct SortedAnswer: Sendable {
    /// The status code, or `nil` when no answer comes.
    let status: Int?

    /// The body.
    let body: String

    /// The problem it has to become.
    let problem: SignInProblem

    /// Creates an answer.
    ///
    /// - Parameters:
    ///   - status: The status code, or `nil` when no answer comes.
    ///   - body: The body.
    ///   - problem: The problem it has to become.
    init(_ status: Int?, _ body: String, _ problem: SignInProblem) {
        self.status = status
        self.body = body
        self.problem = problem
    }
}

/// Covers what the sign-in screen does with each way a sign-in can go.
@MainActor
@Suite("Sign-in")
struct SignInModelTests {
    /// The saved session.
    private let vault = FakeVault()

    /// The answer of a server that accepts the passkey.
    private static let accepted = (200, #"{"access_token":"a1"}"#)

    /// The whole way through.
    @Test("Signs in with a passkey and saves the session")
    func signsIn() async throws {
        let model = try model()

        let session = await model.signInWithPasskey(FakeAuthorizer(.passkey))

        #expect(session != nil)
        #expect(session?.id == vault.stored?.id)
        #expect(vault.stored?.refreshToken.cookie.value == "wp_refresh=r1")
        #expect(model.problem == nil)
        #expect(!model.isWorking)
    }

    /// Closing the sheet is a choice and needs no message.
    @Test("Returns quietly when the person closes the sheet")
    func cancels() async throws {
        let model = try model()

        #expect(await model.signInWithPasskey(FakeAuthorizer(.closed)) == nil)

        #expect(model.problem == nil)
        #expect(vault.stored == nil)
        #expect(!model.isWorking)
    }

    /// The system's own error is not shown or kept.
    @Test("Says that the passkey did not work when the system fails")
    func systemFails() async throws {
        let model = try model()

        #expect(await model.signInWithPasskey(FakeAuthorizer(.fails)) == nil)

        #expect(model.problem == .passkeyNotAccepted)
        #expect(vault.stored == nil)
    }

    /// Each answer leads to what the person can do about it.
    @Test(
        "Sorts the server's answers",
        arguments: [
            SortedAnswer(200, #"{"mfa_required":true}"#, .secondFactorNeeded),
            SortedAnswer(200, "<html>", .serverBusy),
            SortedAnswer(401, "{}", .passkeyNotAccepted),
            SortedAnswer(403, "{}", .passkeyNotAccepted),
            SortedAnswer(429, "{}", .serverBusy),
            SortedAnswer(503, "{}", .serverBusy),
            SortedAnswer(nil, "", .offline),
        ]
    )
    func sortsAnswers(answer: SortedAnswer) async throws {
        let model = try model(verify: (answer.status, answer.body))

        #expect(await model.signInWithPasskey(FakeAuthorizer(.passkey)) == nil)

        #expect(model.problem == answer.problem)
        #expect(vault.stored == nil)
    }

    /// A build must never ask for another site's passkey.
    @Test("Never asks for a passkey of another site")
    func refusesOtherSite() async throws {
        let model = try model(site: "example.com")
        let authorizer = FakeAuthorizer(.passkey)

        #expect(await model.signInWithPasskey(authorizer) == nil)

        #expect(authorizer.asked == 0)
        #expect(model.problem == .passkeyNotAccepted)
    }

    /// The passkey worked, so the person should not have to use it again.
    @Test("Saves again without another sign-in")
    func savesAgain() async throws {
        let model = try model()
        let authorizer = FakeAuthorizer(.passkey)
        vault.setFails(true)

        #expect(await model.signInWithPasskey(authorizer) == nil)
        #expect(model.problem == .notSaved)
        #expect(model.saveAgain() == nil)
        #expect(model.problem == .notSaved)
        vault.setFails(false)

        #expect(model.saveAgain() != nil)
        #expect(model.problem == nil)
        #expect(authorizer.asked == 1)
        #expect(vault.stored?.refreshToken.cookie.value == "wp_refresh=r1")
        #expect(model.saveAgain() == nil)
    }

    /// Two taps must not open two sheets.
    @Test("Runs one sign-in at a time")
    func runsOnce() async throws {
        let model = try model()
        let second = FakeAuthorizer(.passkey)
        let first = FakeAuthorizer(.passkey) {
            #expect(model.isWorking)
            #expect(await model.signInWithPasskey(second) == nil)
        }

        #expect(await model.signInWithPasskey(first) != nil)

        #expect(second.asked == 0)
    }

    /// Without a browser sign-in there is nothing to offer.
    @Test("Offers no browser until there is one")
    func offersNoBrowser() async throws {
        let model = try model()

        #expect(!model.offersBrowser)
        #expect(await model.signInWithBrowser() == nil)
        #expect(model.problem == nil)
        #expect(model.host == "standupless.dev")
    }

    /// The browser's tokens start a session the same way.
    @Test("Signs in through the browser once there is one")
    func signsInWithBrowser() async throws {
        let refreshToken = try #require(RefreshToken(cookie: "wp_refresh=r2"))
        let model = try model {
            SignInTokens(accessToken: Secret("a2"), refreshToken: refreshToken)
        }

        #expect(model.offersBrowser)
        #expect(await model.signInWithBrowser() != nil)
        #expect(vault.stored?.refreshToken == refreshToken)
    }

    /// A browser sign-in can fail for reasons of its own.
    @Test("Reports a browser sign-in that failed")
    func browserFails() async throws {
        let model = try model { throw URLError(.unknown) }

        #expect(await model.signInWithBrowser() == nil)
        #expect(model.problem == .browserFailed)
    }

    /// A staging build adds the staging gate's cookies to what the session calls send.
    @Test("Sends passkey calls the way the session's calls are sent")
    func sharesSender() async throws {
        let paths = OSAllocatedUnfairLock<[String?]>(initialState: [])
        let server = try #require(APIServer(appHost: "standupless.dev"))
        let sessions = SessionAPI(server: server) { request in
            paths.withLock { $0.append(request.url?.lastPathComponent) }
            throw URLError(.notConnectedToInternet)
        }
        let model = SignInModel(
            services: SessionServices(api: sessions, vault: vault) { _ in }
        )

        #expect(await model.signInWithPasskey(FakeAuthorizer(.passkey)) == nil)
        #expect(model.problem == .offline)
        #expect(paths.withLock { $0 } == ["options"])
    }

    /// The system checks the person only when it is told to.
    @Test("Insists on checking the person")
    func requiresVerification() async throws {
        let challenge = try await api().challenge()

        let request = SystemPasskeyAuthorizer.request(for: challenge)

        #expect(request.userVerificationPreference == .required)
        #expect(request.relyingPartyIdentifier == "standupless.dev")
        #expect(request.challenge == Data(0..<32))
    }

    /// Creates a model.
    ///
    /// - Parameters:
    ///   - verify: How the server answers the passkey. No status means that it cannot be reached.
    ///   - site: The site the server asks for.
    ///   - browser: The browser sign-in, if there is one.
    /// - Returns: The model.
    /// - Throws: An error when the host is not usable.
    private func model(
        verify: (Int?, String) = accepted,
        site: String = "standupless.dev",
        browser: BrowserSignIn? = nil
    ) throws -> SignInModel {
        let server = try #require(APIServer(appHost: "standupless.dev"))
        let sessions = SessionAPI(server: server) { _ in throw URLError(.unknown) }
        return SignInModel(
            services: SessionServices(api: sessions, vault: vault) { _ in },
            passkeys: try api(verify: verify, site: site),
            browser: browser
        )
    }

    /// Creates the passkey calls over a server that answers as told.
    ///
    /// - Parameters:
    ///   - verify: How the server answers the passkey. No status means that it cannot be reached.
    ///   - site: The site the server asks for.
    /// - Returns: The calls.
    /// - Throws: An error when the host is not usable.
    private func api(
        verify: (Int?, String) = accepted,
        site: String = "standupless.dev"
    ) throws -> PasskeyAPI {
        let options = """
            {"challenge_id":"c1","publicKey":{"rpId":"\(site)",\
            "challenge":"AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"}}
            """
        return PasskeyAPI(server: try #require(APIServer(appHost: "standupless.dev"))) { request in
            let asksForOptions = request.url?.lastPathComponent == "options"
            let (status, body) = asksForOptions ? (200, options) : verify
            guard let status, let url = request.url else {
                throw URLError(.notConnectedToInternet)
            }
            let response = HTTPURLResponse(
                url: url,
                statusCode: status,
                httpVersion: nil,
                headerFields: ["Set-Cookie": "wp_refresh=r1"]
            )
            return (Data(body.utf8), try #require(response))
        }
    }
}

/// Stands in for the system's passkey sheet.
@MainActor
final class FakeAuthorizer: PasskeyAuthorizer {
    /// What the person or the system does.
    enum Outcome {
        /// A passkey answers.
        case passkey

        /// The person closes the sheet.
        case closed

        /// The system reports an error.
        case fails
    }

    /// How often a passkey was asked for.
    private(set) var asked = 0

    /// What happens.
    private let outcome: Outcome

    /// Runs while the sheet is open.
    private let whileOpen: @MainActor () async -> Void

    /// Creates the stand-in.
    ///
    /// - Parameters:
    ///   - outcome: What happens.
    ///   - whileOpen: Runs while the sheet is open.
    init(_ outcome: Outcome, whileOpen: @escaping @MainActor () async -> Void = {}) {
        self.outcome = outcome
        self.whileOpen = whileOpen
    }

    /// Answers as told.
    func answer(_ challenge: PasskeyChallenge) async throws -> PasskeyAssertion? {
        asked += 1
        await whileOpen()
        switch outcome {
        case .passkey:
            return PasskeyAssertion(
                credentialID: Data([1]),
                clientData: Data([2]),
                authenticatorData: Data([3]),
                signature: Data([4]),
                userHandle: Data([5])
            )
        case .closed:
            return nil
        case .fails:
            throw ASAuthorizationError(.failed)
        }
    }
}
