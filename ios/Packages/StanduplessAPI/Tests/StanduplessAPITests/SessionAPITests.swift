import Foundation
import Testing

import struct os.OSAllocatedUnfairLock

@testable import StanduplessAPI

/// An answer to a refresh that brings no tokens.
struct Refusal: Sendable {
    /// The status code.
    let status: Int

    /// The body.
    let body: String

    /// The error it has to become, or `nil` when it ends the session.
    let error: RefreshError?

    /// Creates an answer.
    ///
    /// - Parameters:
    ///   - status: The status code.
    ///   - body: The body.
    ///   - error: The error it has to become, or `nil` when it ends the session.
    init(_ status: Int, _ body: String, _ error: RefreshError?) {
        self.status = status
        self.body = body
        self.error = error
    }
}

/// Covers the calls that keep a session going and end it.
@Suite("Session API")
struct SessionAPITests {
    /// The server refuses a refresh without the mark, so the query is part of the contract.
    @Test("Refreshes at the marked path with only the refresh cookie")
    func sendsMarkedRefresh() async throws {
        let sent = OSAllocatedUnfairLock<[URLRequest]>(initialState: [])
        let api = SessionAPI(server: try .production()) { request in
            sent.withLock { $0.append(request) }
            let body = #"{"access_token":"new"}"#
            return try Self.answer(request, 200, body, cookie: "wp_refresh=r2")
        }

        let answer = try await api.refresh(token("wp_refresh=r1"), timeout: 5)

        #expect(
            answer == .renewed(accessToken: Secret("new"), refreshToken: try token("wp_refresh=r2"))
        )
        let request = try #require(sent.withLock { $0 }.first)
        #expect(
            request.url?.absoluteString == "https://api.standupless.dev/api/auth/refresh?v=2"
        )
        #expect(request.httpMethod == "POST")
        #expect(request.httpBody == nil)
        #expect(request.timeoutInterval == 5)
        #expect(
            request.allHTTPHeaderFields == [
                "Cookie": "wp_refresh=r1", "Accept": "application/json",
            ]
        )
    }

    /// Only the server's own word about the session ends it.
    @Test(
        "Tells an ended session from every other refusal",
        arguments: [
            Refusal(401, #"{"error_code":"NO_SESSION"}"#, nil),
            Refusal(401, #"{"error_code":"ACCOUNT_DELETED"}"#, nil),
            Refusal(401, #"{"error_code":"ACCOUNT_DISABLED"}"#, nil),
            Refusal(401, #"{"error_code":"ACCOUNT_IS_AGENT"}"#, nil),
            Refusal(401, #"{"error_code":"PAGE_OUT_OF_DATE"}"#, .refused(status: 401)),
            Refusal(401, "", .refused(status: 401)),
            Refusal(403, #"{"error_code":"NO_SESSION"}"#, .refused(status: 403)),
            Refusal(429, "{}", .refused(status: 429)),
            Refusal(503, #"{"error_code":"NO_SESSION"}"#, .serverFailure(status: 503)),
            Refusal(200, #"{"access_token":"new"}"#, .unusableAnswer),
            Refusal(200, "<html>", .unusableAnswer),
        ] as [Refusal]
    )
    func readsRefusals(refusal: Refusal) async throws {
        let api = SessionAPI(server: try .production()) { request in
            try Self.answer(request, refusal.status, refusal.body)
        }

        if let error = refusal.error {
            await #expect(throws: error) {
                try await api.refresh(token("wp_refresh=r1"), timeout: 5)
            }
        } else {
            #expect(try await api.refresh(token("wp_refresh=r1"), timeout: 5) == .ended)
        }
    }

    /// Being offline says nothing about the session.
    @Test("Reports a missing answer by its code alone")
    func reportsMissingAnswer() async throws {
        let api = SessionAPI(server: try .production()) { _ in throw URLError(.timedOut) }

        await #expect(throws: RefreshError.noAnswer(.timedOut)) {
            try await api.refresh(token("wp_refresh=r1"), timeout: 5)
        }
    }

    /// Signing out needs the cookie and cannot fail.
    @Test("Signs out with the refresh cookie")
    func signsOut() async throws {
        let sent = OSAllocatedUnfairLock<[URLRequest]>(initialState: [])
        let api = SessionAPI(server: try .production()) { request in
            sent.withLock { $0.append(request) }
            throw URLError(.notConnectedToInternet)
        }

        await api.signOut(try token("wp_refresh=r1"))

        let request = try #require(sent.withLock { $0 }.first)
        #expect(request.url?.absoluteString == "https://api.standupless.dev/api/auth/logout")
        #expect(request.value(forHTTPHeaderField: "Cookie") == "wp_refresh=r1")
    }

    /// Other environments name the cookie differently, and other cookies may come along.
    @Test(
        "Finds the refresh cookie in a response",
        arguments: [
            ("wp_refresh=abc-_1; Path=/api/auth; HttpOnly; Secure", "wp_refresh=abc-_1"),
            (
                "a=b; Expires=Wed, 01 Jan 2031 00:00:00 GMT, wp_refresh_staging=abc; Secure",
                "wp_refresh_staging=abc"
            ),
            (#"wp_refresh=""; Max-Age=0"#, nil),
            ("other=abc", nil),
        ] as [(String, String?)]
    )
    func findsCookie(header: String, expected: String?) throws {
        let url = try APIServer.production().baseURL
        let response = try #require(
            HTTPURLResponse(
                url: url, statusCode: 200, httpVersion: nil, headerFields: ["Set-Cookie": header]
            )
        )

        #expect(RefreshToken(response: response)?.cookie.value == expected)
    }

    /// A stored value goes into a header, so it must not be able to add to it.
    @Test(
        "Refuses a stored value that is not a refresh cookie",
        arguments: [
            "", "abc", "wp_refresh=", "other=abc", "wp_refresh=a; b=c", "wp_refresh=a\r\nX: y",
        ]
    )
    func refusesOtherValues(cookie: String) {
        #expect(RefreshToken(cookie: cookie) == nil)
    }

    /// Logs are made of descriptions, so none may hold a token.
    @Test("Never shows a token")
    func hidesTokens() throws {
        let answer = RefreshAnswer.renewed(
            accessToken: Secret("access-value"),
            refreshToken: try token("wp_refresh=refresh-value")
        )
        var dumped = ""
        dump(answer, to: &dumped)

        for text in ["\(answer)", String(reflecting: answer), dumped] {
            #expect(!text.contains("access-value"))
            #expect(!text.contains("refresh-value"))
        }
    }

    /// Makes a refresh token.
    ///
    /// - Parameter cookie: The cookie.
    /// - Returns: The token.
    /// - Throws: An error when the cookie is not valid.
    private func token(_ cookie: String) throws -> RefreshToken {
        try #require(RefreshToken(cookie: cookie))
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
        cookie: String? = nil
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
