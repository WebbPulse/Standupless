import Foundation
import Testing

import struct os.OSAllocatedUnfairLock

@testable import StanduplessAPI

/// An answer to a code that signs nobody in.
struct BrowserRefusal: Sendable {
    /// The status code.
    let status: Int

    /// The body.
    let body: String

    /// The error it has to become.
    let error: BrowserSignInError

    /// Creates an answer.
    ///
    /// - Parameters:
    ///   - status: The status code.
    ///   - body: The body.
    ///   - error: The error it has to become.
    init(_ status: Int, _ body: String, _ error: BrowserSignInError) {
        self.status = status
        self.body = body
        self.error = error
    }
}

/// Covers the handoff page's address, its callback and the trade of its code.
@Suite("Browser sign-in API")
struct BrowserSignInAPITests {
    /// The page reads exactly these names, and the last one keeps prices off it.
    @Test("Opens the handoff page of its own environment")
    func makesPage() throws {
        let page = try api().page(challenge: "abc-_123")

        #expect(
            page?.absoluteString
                == "https://standupless.dev/desktop-handoff"
                + "?code_challenge=abc-_123&scheme=standupless&in-app=1"
        )
    }

    /// This is what the page sends.
    @Test("Reads the code", arguments: ["a", "Ab9-_", String(repeating: "z", count: 128)])
    func readsCode(code: String) throws {
        let callback = try #require(URL(string: "standupless://auth/handoff?code=\(code)"))

        #expect(try api().code(in: callback) == Secret(code))
    }

    /// Another app or page can open an address too, so nothing close to the real one counts.
    @Test(
        "Refuses every other address",
        arguments: [
            "standupless-staging://auth/handoff?code=abc", "https://auth/handoff?code=abc",
            "standupless:auth/handoff?code=abc", "standupless:///auth/handoff?code=abc",
            "standupless://evil/handoff?code=abc", "standupless://auth.evil/handoff?code=abc",
            "standupless://user@auth/handoff?code=abc", "standupless://auth:443/handoff?code=abc",
            "standupless://auth/handoff/?code=abc", "standupless://auth//handoff?code=abc",
            "standupless://auth/x/../handoff?code=abc", "standupless://auth/other?code=abc",
            "standupless://auth/handoff", "standupless://auth/handoff?code",
            "standupless://auth/handoff?code=", "standupless://auth/handoff?CODE=abc",
            "standupless://auth/handoff?code=abc&code=def",
            "standupless://auth/handoff?code=abc&state=x",
            "standupless://auth/handoff?state=x&code=abc",
            "standupless://auth/handoff?code=abc#x", "standupless://auth/handoff#?code=abc",
            "standupless://auth/handoff?code=a%62c", "standupless://auth/handoff?code=abc%0A",
            "standupless://auth/handoff?code=a+b", "standupless://auth/handoff?code=a.b",
            "standupless://auth/handoff?code=" + String(repeating: "z", count: 129),
        ]
    )
    func refusesOthers(address: String) throws {
        let callback = try #require(URL(string: address))

        #expect(try api().code(in: callback) == nil)
    }

    /// The server reads exactly these names.
    @Test("Redeems the code with its verifier")
    func redeems() async throws {
        let sent = OSAllocatedUnfairLock<[URLRequest]>(initialState: [])
        let api = try api { request in
            sent.withLock { $0.append(request) }
            return try Self.answer(request, 200, #"{"access_token":"a1","expires_in":900}"#)
        }

        let tokens = try await api.redeem(Secret("c1"), verifier: Secret("v1"))

        #expect(tokens.accessToken == Secret("a1"))
        #expect(tokens.refreshToken == RefreshToken(cookie: "wp_refresh=r1"))
        let request = try #require(sent.withLock { $0 }.first)
        #expect(
            request.url?.absoluteString
                == "https://api.standupless.dev/api/auth/desktop-handoff/exchange"
        )
        #expect(request.httpMethod == "POST")
        #expect(
            request.allHTTPHeaderFields == [
                "Accept": "application/json", "Content-Type": "application/json",
            ]
        )
        let body = try #require(request.httpBody)
        #expect(
            try JSONDecoder().decode([String: String].self, from: body) == [
                "code": "c1", "code_verifier": "v1", "scheme": "standupless",
            ]
        )
    }

    /// Each answer leads to something else the person can do.
    @Test(
        "Tells a sign-in from every other answer",
        arguments: [
            BrowserRefusal(200, "<html>", .unusableAnswer),
            BrowserRefusal(200, "{}", .unusableAnswer),
            BrowserRefusal(200, #"{"access_token":""}"#, .unusableAnswer),
            BrowserRefusal(302, "", .refused(status: 302)),
            BrowserRefusal(400, #"{"error_code":"HANDOFF_INVALID"}"#, .codeNotAccepted),
            BrowserRefusal(403, "{}", .refused(status: 403)),
            BrowserRefusal(404, #"{"error_code":"HANDOFF_DISABLED"}"#, .refused(status: 404)),
            BrowserRefusal(429, "{}", .refused(status: 429)),
            BrowserRefusal(503, "{}", .refused(status: 503)),
        ]
    )
    func readsRefusals(refusal: BrowserRefusal) async throws {
        let api = try api { try Self.answer($0, refusal.status, refusal.body) }

        await #expect(throws: refusal.error) {
            try await api.redeem(Secret("c1"), verifier: Secret("v1"))
        }
    }

    /// Without a refresh token the session would end within minutes.
    @Test("Refuses an answer without a refresh token")
    func needsRefreshToken() async throws {
        let api = try api { try Self.answer($0, 200, #"{"access_token":"a1"}"#, cookie: nil) }

        await #expect(throws: BrowserSignInError.unusableAnswer) {
            try await api.redeem(Secret("c1"), verifier: Secret("v1"))
        }
    }

    /// The system's error can name the address and more, so only its code is kept.
    @Test("Reports a missing answer by its code alone")
    func reportsMissingAnswer() async throws {
        let api = try api { _ in throw URLError(.timedOut) }

        await #expect(throws: BrowserSignInError.noAnswer(.timedOut)) {
            try await api.redeem(Secret("c1"), verifier: Secret("v1"))
        }
    }

    /// Creates the production calls.
    ///
    /// - Parameter send: What answers the requests. Left out, nothing can be reached.
    /// - Returns: The calls.
    /// - Throws: An error when the host is not usable.
    private func api(
        send: @escaping SessionAPI.Send = { _ in throw URLError(.unknown) }
    ) throws -> BrowserSignInAPI {
        BrowserSignInAPI(
            host: "standupless.dev",
            scheme: "standupless",
            server: try .production(),
            send: send
        )
    }

    /// Makes an answer.
    ///
    /// - Parameters:
    ///   - request: The request to answer.
    ///   - status: The status code.
    ///   - body: The body.
    ///   - cookie: The cookie to set, if any.
    /// - Returns: The body and the response.
    /// - Throws: An error when the response cannot be made.
    private static func answer(
        _ request: URLRequest,
        _ status: Int,
        _ body: String,
        cookie: String? = "wp_refresh=r1; HttpOnly; Secure; Path=/api/auth; SameSite=lax"
    ) throws -> (Data, URLResponse) {
        let response = HTTPURLResponse(
            url: try #require(request.url),
            statusCode: status,
            httpVersion: nil,
            headerFields: cookie.map { ["Set-Cookie": $0] }
        )
        return (Data(body.utf8), try #require(response))
    }
}
