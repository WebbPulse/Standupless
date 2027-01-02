import Foundation
import StanduplessAPI
import Testing

import struct os.OSAllocatedUnfairLock

@testable import StanduplessKit

/// Covers a browser sign-in from the page to the tokens.
@MainActor
@Suite("Browser sign-in")
struct BrowserSignInFlowTests {
    /// The stand-in Keychain.
    private let fake = FakePendingKeychain()

    /// The bodies that were sent to redeem a code.
    private let sent = OSAllocatedUnfairLock<[Data]>(initialState: [])

    /// The whole way through.
    @Test("Redeems the page's code with the verifier behind its challenge")
    func signsIn() async throws {
        let web = FakeWeb { [fake] _ in
            #expect(fake.items.count == 1)
            return URL(string: "standupless://auth/handoff?code=c1")
        }

        let tokens = try await flow(web).signIn()

        #expect(tokens?.accessToken == Secret("a1"))
        #expect(tokens?.refreshToken.cookie.value == "wp_refresh=r1")
        #expect(fake.items.isEmpty)
        #expect(web.schemes == ["standupless"])
        let body = try #require(sent.withLock { $0 }.first)
        let exchange = try JSONDecoder().decode([String: String].self, from: body)
        #expect(exchange["code"] == "c1")
        let verifier = try #require(exchange["code_verifier"])
        let key = try #require(ProofKey(verifier: Secret(verifier)))
        let page = try #require(web.pages.first)
        #expect(page.absoluteString.contains("code_challenge=\(key.challenge)&"))
        #expect(!page.absoluteString.contains(verifier))
    }

    /// Closing the page is a choice, and leaves nothing behind.
    @Test("Returns quietly when the person closes the page")
    func cancels() async throws {
        #expect(try await flow(FakeWeb { _ in nil }).signIn() == nil)

        #expect(fake.items.isEmpty)
        #expect(sent.withLock { $0 }.isEmpty)
    }

    /// A page that could not be shown leaves nothing behind either.
    @Test("Removes the verifier when the page fails")
    func pageFails() async throws {
        let flow = try flow(FakeWeb { _ in throw URLError(.unknown) })

        await #expect(throws: URLError.self) { try await flow.signIn() }

        #expect(fake.items.isEmpty)
    }

    /// Nothing is sent for an address the page does not make.
    @Test("Refuses a callback of another shape")
    func refusesCallback() async throws {
        let flow = try flow(FakeWeb { _ in URL(string: "standupless://evil/handoff?code=c1") })

        await #expect(throws: SignInProblem.browserFailed) { try await flow.signIn() }

        #expect(fake.items.isEmpty)
        #expect(sent.withLock { $0 }.isEmpty)
    }

    /// The verifier goes away on time even while the page is still open.
    @Test("Gives up on a page that takes too long")
    func expires() async throws {
        let web = FakeWeb { [fake] _ in
            for _ in 0..<500 where !fake.items.isEmpty {
                try await Task.sleep(for: .milliseconds(10))
            }
            #expect(fake.items.isEmpty)
            return URL(string: "standupless://auth/handoff?code=c1")
        }
        let flow = try flow(web, lifetime: 0.05)

        await #expect(throws: SignInProblem.browserExpired) { try await flow.signIn() }

        #expect(sent.withLock { $0 }.isEmpty)
    }

    /// Each answer leads to what the person can do about it.
    @Test(
        "Sorts the server's answers",
        arguments: [
            (nil, .offline), (200, .serverBusy), (400, .browserExpired), (403, .browserFailed),
            (404, .browserFailed), (429, .serverBusy), (503, .serverBusy),
        ] as [(Int?, SignInProblem)]
    )
    func sortsAnswers(status: Int?, problem: SignInProblem) async throws {
        let web = FakeWeb { _ in URL(string: "standupless://auth/handoff?code=c1") }
        let flow = try flow(web, status: status, body: "{}")
        let vault = FakeVault()
        let server = try #require(APIServer(appHost: "standupless.dev"))
        let sessions = SessionAPI(server: server) { _ in throw URLError(.unknown) }
        let model = SignInModel(
            services: SessionServices(api: sessions, vault: vault) { _ in },
            browser: { try await flow.signIn() }
        )

        #expect(await model.signInWithBrowser() == nil)

        #expect(model.problem == problem)
        #expect(vault.stored == nil)
        #expect(fake.items.isEmpty)
    }

    /// The app can be closed while the page is open.
    @Test("Discards what an earlier run left, but not what is in use")
    func discardsLeftover() async throws {
        let store = PendingVerifierStore(host: "standupless.dev", keychain: fake.keychain)
        try store.save(Secret("v1"), for: UUID())
        let web = FakeWeb { _ in nil }
        let flow = try flow(web)

        flow.discardLeftover()
        #expect(fake.items.isEmpty)

        web.whileOpen = { [fake] _ in
            flow.discardLeftover()
            #expect(fake.items.count == 1)
            return nil
        }
        #expect(try await flow.signIn() == nil)
        #expect(web.pages.count == 1)
        web.whileOpen = { _ in nil }
    }

    /// Creates a flow over the stand-ins.
    ///
    /// - Parameters:
    ///   - web: Shows the page.
    ///   - lifetime: How long a verifier can be used, in seconds.
    ///   - status: How the server answers. No status means that it cannot be reached.
    ///   - body: The body of the server's answer.
    /// - Returns: The flow.
    /// - Throws: An error when the host is not usable.
    private func flow(
        _ web: FakeWeb,
        lifetime: TimeInterval = 600,
        status: Int? = 200,
        body: String = #"{"access_token":"a1"}"#
    ) throws -> BrowserSignInFlow {
        let server = try #require(APIServer(appHost: "standupless.dev"))
        let api = BrowserSignInAPI(
            host: "standupless.dev",
            scheme: "standupless",
            server: server
        ) { [sent] request in
            sent.withLock { $0.append(request.httpBody ?? Data()) }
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
        return BrowserSignInFlow(
            api: api,
            verifiers: PendingVerifierStore(
                host: "standupless.dev",
                keychain: fake.keychain,
                lifetime: lifetime
            ),
            web: web
        )
    }
}

/// Stands in for the system's sign-in browser.
@MainActor
final class FakeWeb: WebAuthenticator {
    /// The pages that were opened.
    private(set) var pages: [URL] = []

    /// The schemes that were waited for.
    private(set) var schemes: [String] = []

    /// What happens while the page is open.
    var whileOpen: @MainActor (URL) async throws -> URL?

    /// Creates the stand-in.
    ///
    /// - Parameter whileOpen: What happens while the page is open.
    init(whileOpen: @escaping @MainActor (URL) async throws -> URL?) {
        self.whileOpen = whileOpen
    }

    /// Answers as told.
    func open(_ page: URL, returningTo scheme: String) async throws -> URL? {
        pages.append(page)
        schemes.append(scheme)
        return try await whileOpen(page)
    }
}
