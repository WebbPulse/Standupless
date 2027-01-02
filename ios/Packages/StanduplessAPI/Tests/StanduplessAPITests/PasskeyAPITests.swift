import Foundation
import Testing

import struct os.OSAllocatedUnfairLock

@testable import StanduplessAPI

/// An answer to a passkey that signs nobody in.
struct PasskeyRefusal: Sendable {
    /// The status code.
    let status: Int

    /// The body.
    let body: String

    /// The error it has to become.
    let error: PasskeyError

    /// Creates an answer.
    ///
    /// - Parameters:
    ///   - status: The status code.
    ///   - body: The body.
    ///   - error: The error it has to become.
    init(_ status: Int, _ body: String, _ error: PasskeyError) {
        self.status = status
        self.body = body
        self.error = error
    }
}

/// Covers the calls that sign somebody in with a passkey.
@Suite("Passkey API")
struct PasskeyAPITests {
    /// The bytes 0 to 31 as the server sends them.
    private static let challenge = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"

    /// An answer whose parts need both special characters or padding.
    private static let assertion = PasskeyAssertion(
        credentialID: Data([0xfb, 0xff, 0xfe]),
        clientData: Data(#"{"type":"webauthn.get"}"#.utf8),
        authenticatorData: Data([0xff]),
        signature: Data([0x30, 0x45]),
        userHandle: Data("user".utf8)
    )

    /// An email would tell the server who is asking before anything is proved, so none is sent.
    @Test("Asks for a challenge that any passkey can answer")
    func asksForChallenge() async throws {
        let sent = OSAllocatedUnfairLock<[URLRequest]>(initialState: [])
        let api = PasskeyAPI(server: try .production()) { request in
            sent.withLock { $0.append(request) }
            return try Self.answer(request, 200, Self.options())
        }

        let challenge = try await api.challenge()

        #expect(challenge.bytes == Data(0..<32))
        #expect(challenge.relyingParty == "standupless.dev")
        #expect(challenge.id.value == "c1")
        let request = try #require(sent.withLock { $0 }.first)
        #expect(
            request.url?.absoluteString
                == "https://api.standupless.dev/api/auth/login/passkey/options"
        )
        #expect(request.httpMethod == "POST")
        #expect(request.httpBody == Data("{}".utf8))
        #expect(
            request.allHTTPHeaderFields == [
                "Accept": "application/json", "Content-Type": "application/json",
            ]
        )
    }

    /// A passkey must only ever be asked for on behalf of this build's own site.
    @Test(
        "Refuses another site's options",
        arguments: ["staging.standupless.dev", "api.standupless.dev", "example.com", ""]
    )
    func refusesOtherSite(site: String) async throws {
        let api = PasskeyAPI(server: try .production()) {
            try Self.answer($0, 200, Self.options(site: site))
        }

        await #expect(throws: PasskeyError.wrongSite) { try await api.challenge() }
    }

    /// Nothing is signed unless the challenge is whole.
    @Test(
        "Refuses options it cannot use",
        arguments: [
            "", "{}", options(id: ""), options(challenge: ""), options(challenge: "AAEC"),
            options(challenge: "not base64url, but long enough to be one"),
        ]
    )
    func refusesBadOptions(body: String) async throws {
        let api = PasskeyAPI(server: try .production()) { try Self.answer($0, 200, body) }

        await #expect(throws: PasskeyError.unusableAnswer) { try await api.challenge() }
    }

    /// The server reads exactly these names, in base64url without padding.
    @Test("Sends the answer as the server reads it")
    func sendsAssertion() async throws {
        let sent = OSAllocatedUnfairLock<[URLRequest]>(initialState: [])
        let api = PasskeyAPI(server: try .production()) { request in
            sent.withLock { $0.append(request) }
            return try Self.answer(
                request,
                200,
                #"{"access_token":"a1"}"#,
                cookie: "wp_refresh=r1; HttpOnly; Secure; Path=/api/auth; SameSite=lax"
            )
        }

        let tokens = try await api.signIn(with: Self.assertion, for: Self.issued)

        #expect(tokens.accessToken == Secret("a1"))
        #expect(tokens.refreshToken == RefreshToken(cookie: "wp_refresh=r1"))
        let request = try #require(sent.withLock { $0 }.first)
        #expect(
            request.url?.absoluteString
                == "https://api.standupless.dev/api/auth/login/passkey/verify"
        )
        let expected = """
            {"challenge_id":"c1","credential":{"id":"-__-","rawId":"-__-","type":"public-key",\
            "response":{"clientDataJSON":"eyJ0eXBlIjoid2ViYXV0aG4uZ2V0In0",\
            "authenticatorData":"_w","signature":"MEU","userHandle":"dXNlcg"}}}
            """
        #expect(try Self.json(request.httpBody) == Self.json(Data(expected.utf8)))
    }

    /// The server takes a missing user handle, and an empty one means the same.
    @Test("Leaves out an empty user handle")
    func leavesOutUserHandle() {
        let assertion = PasskeyAssertion(
            credentialID: Data([1]),
            clientData: Data([2]),
            authenticatorData: Data([3]),
            signature: Data([4]),
            userHandle: Data()
        )

        #expect(assertion.userHandle == nil)
    }

    /// A 200 is not always a sign-in.
    @Test(
        "Tells a sign-in from every other answer",
        arguments: [
            PasskeyRefusal(
                200, #"{"mfa_required":true,"mfa_ticket":"t","factors":["totp"]}"#,
                .secondFactorNeeded
            ),
            PasskeyRefusal(200, #"{"access_token":"a1"}"#, .unusableAnswer),
            PasskeyRefusal(200, "<html>", .unusableAnswer),
            PasskeyRefusal(302, "", .refused(status: 302)),
            PasskeyRefusal(401, #"{"error_code":"PASSKEY_REJECTED"}"#, .refused(status: 401)),
            PasskeyRefusal(429, "{}", .refused(status: 429)),
            PasskeyRefusal(503, "{}", .refused(status: 503)),
        ]
    )
    func readsRefusals(refusal: PasskeyRefusal) async throws {
        let api = PasskeyAPI(server: try .production()) {
            try Self.answer($0, refusal.status, refusal.body)
        }

        await #expect(throws: refusal.error) {
            try await api.signIn(with: Self.assertion, for: Self.issued)
        }
    }

    /// The system's error can name the address and more, so only its code is kept.
    @Test("Reports a missing answer by its code alone")
    func reportsMissingAnswer() async throws {
        let api = PasskeyAPI(server: try .production()) { _ in throw URLError(.timedOut) }

        await #expect(throws: PasskeyError.noAnswer(.timedOut)) { try await api.challenge() }
    }

    /// Descriptions end up in logs and crash reports.
    @Test("Describes nothing that is secret")
    func hidesSecrets() throws {
        let tokens = SignInTokens(
            accessToken: Secret("a1"),
            refreshToken: try #require(RefreshToken(cookie: "wp_refresh=r1"))
        )
        var text = "\(Self.issued) \([Self.issued]) \(Self.assertion) \(tokens)"
        dump(Self.issued, to: &text)
        dump(Self.assertion, to: &text)
        dump(tokens, to: &text)

        for secret in ["c1", "32 bytes", "-__-", "MEU", "dXNlcg", "a1", "r1"] {
            #expect(!text.contains(secret))
        }
    }

    /// Base64url has to survive every length of padding.
    @Test("Reads back what it writes", arguments: 0..<6)
    func roundTrips(count: Int) {
        let data = Data(repeating: 0xff, count: count)

        #expect(Data(base64URL: data.base64URL) == data)
    }

    /// The challenge that the answers are for.
    private static let issued = PasskeyChallenge(
        id: Secret("c1"),
        bytes: Data(0..<32),
        relyingParty: "standupless.dev"
    )

    /// Makes the server's options.
    ///
    /// - Parameters:
    ///   - id: Names the challenge.
    ///   - challenge: The challenge in base64url.
    ///   - site: The site the passkey must belong to.
    /// - Returns: The JSON body.
    private static func options(
        id: String = "c1",
        challenge: String = challenge,
        site: String = "standupless.dev"
    ) -> String {
        """
        {"challenge_id":"\(id)","publicKey":{"challenge":"\(challenge)","timeout":60000,\
        "rpId":"\(site)","allowCredentials":[],"userVerification":"preferred"}}
        """
    }

    /// Reads JSON for a comparison that ignores the order of keys.
    ///
    /// - Parameter data: The JSON.
    /// - Returns: The object.
    /// - Throws: An error when it is not a JSON object.
    private static func json(_ data: Data?) throws -> NSDictionary {
        let data = try #require(data)
        return try #require(try JSONSerialization.jsonObject(with: data) as? NSDictionary)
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
