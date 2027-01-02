import Foundation
import HTTPTypes
import OpenAPIRuntime
import StanduplessAPI
import Testing

import struct os.OSAllocatedUnfairLock

@testable import StagingGate

/// Covers which cookies get through the staging gate, and who they are sent to.
@Suite("Staging gate")
struct StagingGateTests {
    /// The time, in seconds.
    private let clock = OSAllocatedUnfairLock<TimeInterval>(initialState: 1_000)

    /// The gate's cookies as a header.
    private static let header =
        "CloudFront-Hash-Algorithm=SHA256; CloudFront-Key-Pair-Id=K1; "
        + "CloudFront-Policy=p-_~; CloudFront-Signature=s-_~"

    /// The staging API.
    private static let api = URL(string: "https://api.staging.standupless.dev")

    /// The refresh token is a cookie too, and must survive.
    @Test("Adds the gate's cookies to a request's own")
    func addsCookies() throws {
        let gate = try gate()
        #expect(gate.open(with: try Self.cookies()) == Self.date(2_000))

        #expect(gate.cookies(addedTo: nil, for: Self.api) == Self.header)
        #expect(
            gate.cookies(addedTo: "wp_refresh=r1", for: Self.api)
                == "wp_refresh=r1; " + Self.header
        )
    }

    /// The cookies open all of staging, so no other server may see them.
    @Test(
        "Sends the cookies to the staging API only",
        arguments: [
            "https://staging.standupless.dev/", "https://api.standupless.dev/",
            "http://api.staging.standupless.dev/", "https://api.staging.standupless.dev:8443/",
            "https://api.staging.standupless.dev.example.com/", "https://example.com/",
        ]
    )
    func staysOnHost(address: String) throws {
        let gate = try gate()
        _ = gate.open(with: try Self.cookies())

        #expect(gate.cookies(addedTo: nil, for: URL(string: address)) == nil)
        #expect(gate.cookies(addedTo: "a=b", for: URL(string: address)) == "a=b")
        #expect(gate.cookies(addedTo: nil, for: nil) == nil)
    }

    /// An expired cookie is useless and is not kept.
    @Test("Drops the cookies when the first one expires")
    func expires() throws {
        let gate = try gate()
        #expect(
            gate.open(with: try Self.cookies(changing: "CloudFront-Policy", expires: 1_500))
                == Self.date(1_500)
        )

        clock.withLock { $0 = 1_499 }
        #expect(gate.cookies(addedTo: nil, for: Self.api) == Self.header)
        clock.withLock { $0 = 1_500 }
        #expect(gate.cookies(addedTo: nil, for: Self.api) == nil)
        clock.withLock { $0 = 1_499 }
        #expect(gate.cookies(addedTo: nil, for: Self.api) == nil)
    }

    /// Anything short of the gate's own full set keeps it closed.
    @Test("Needs every cookie, from the staging site, unexpired and well formed")
    func needsAll() throws {
        let name = "CloudFront-Signature"
        let gate = try gate()
        let sets = [
            [],
            try Self.cookies().filter { $0.name != name },
            try Self.cookies(changing: name, expires: 1_000),
            try Self.cookies(changing: name, expires: nil),
            try Self.cookies(changing: name, domain: ".standupless.dev"),
            try Self.cookies(changing: name, domain: "api.staging.standupless.dev"),
            try Self.cookies(changing: name, isSecure: false),
            try Self.cookies(changing: name, value: "a b"),
            try Self.cookies(changing: name, value: "a,b"),
        ]

        for cookies in sets {
            #expect(gate.open(with: try Self.cookies()) != nil)
            #expect(gate.open(with: cookies) == nil)
            #expect(gate.cookies(addedTo: nil, for: Self.api) == nil)
        }
    }

    /// Without its own cookie, a refresh would sign the person out.
    @Test("Keeps the refresh token when a session refreshes")
    func refreshes() async throws {
        let gate = try gate()
        _ = gate.open(with: try Self.cookies())
        let sent = OSAllocatedUnfairLock<[String?]>(initialState: [])
        let send: SessionAPI.Send = { request in
            sent.withLock { $0.append(request.value(forHTTPHeaderField: "Cookie")) }
            throw URLError(.timedOut)
        }
        let server = try #require(APIServer(appHost: "staging.standupless.dev"))
        let sessions = SessionAPI(server: server, send: gate.sending(through: send))
        let token = try #require(RefreshToken(cookie: "wp_refresh=r1"))

        _ = try? await sessions.refresh(token, timeout: 1)

        #expect(sent.withLock { $0 } == ["wp_refresh=r1; " + Self.header])
    }

    /// The session decides by the error whether to send a refresh again.
    @Test("Passes errors on unchanged")
    func passesErrors() async throws {
        let send: SessionAPI.Send = { _ in throw URLError(.networkConnectionLost) }
        let wrapped = try gate().sending(through: send)
        let request = URLRequest(url: try #require(Self.api))

        await #expect(throws: URLError(.networkConnectionLost)) {
            _ = try await wrapped(request)
        }
    }

    /// The generated client has its own way to the API.
    @Test("Adds the cookies to the generated client's requests")
    func wrapsTransport() async throws {
        let gate = try gate()
        _ = gate.open(with: try Self.cookies())
        let sent = OSAllocatedUnfairLock<[String?]>(initialState: [])
        let stub = StubTransport { request in
            sent.withLock { $0.append(request.headerFields[.cookie]) }
        }
        let transport = gate.sending(through: stub)
        let other = try #require(URL(string: "https://api.standupless.dev"))

        for baseURL in [try #require(Self.api), other] {
            _ = try await transport.send(
                HTTPRequest(method: .get, scheme: nil, authority: nil, path: "/api/me"),
                body: nil,
                baseURL: baseURL,
                operationID: "me"
            )
        }

        #expect(sent.withLock { $0 } == [Self.header, nil])
    }

    /// Descriptions end up in logs and crash reports.
    @Test("Does not describe the cookies")
    func hidesCookies() throws {
        let pass = try #require(
            StagingGatePass(
                cookies: try Self.cookies(),
                host: "staging.standupless.dev",
                now: Self.date(1_000)
            )
        )
        var text = "\(pass) \([pass])"
        dump(pass, to: &text)

        #expect(!text.contains("CloudFront"))
        #expect(!text.contains("s-_~"))
    }

    /// The tester signs in on the gate's own page.
    @Test("Opens the gate's own sign-in page")
    func opensPage() throws {
        #expect(
            try gate().signInPage?.absoluteString == "https://staging.standupless.dev/_auth/login"
        )
    }

    /// Makes a closed gate in front of staging.
    ///
    /// - Returns: The gate.
    /// - Throws: An error when the host is not usable.
    private func gate() throws -> StagingGate {
        let host = "staging.standupless.dev"
        let server = try #require(APIServer(appHost: host))
        return StagingGate(host: host, server: server) { [clock] in
            Self.date(clock.withLock { $0 })
        }
    }

    /// Makes a date.
    ///
    /// - Parameter seconds: The time, in seconds.
    /// - Returns: The date.
    private static func date(_ seconds: TimeInterval) -> Date {
        Date(timeIntervalSince1970: seconds)
    }

    /// Makes the gate's cookies, with one of them changed.
    ///
    /// - Parameters:
    ///   - changed: The name of the cookie to change.
    ///   - value: Its value, or `nil` for the usual one.
    ///   - domain: Its domain.
    ///   - expires: When it expires, in seconds, or `nil` for a session cookie.
    ///   - isSecure: Whether it is for HTTPS only.
    /// - Returns: The cookies.
    /// - Throws: An error when a cookie cannot be made.
    private static func cookies(
        changing changed: String = "",
        value: String? = nil,
        domain: String = ".staging.standupless.dev",
        expires: TimeInterval? = 2_000,
        isSecure: Bool = true
    ) throws -> [HTTPCookie] {
        let values = [
            "CloudFront-Policy": "p-_~", "CloudFront-Signature": "s-_~",
            "CloudFront-Key-Pair-Id": "K1", "CloudFront-Hash-Algorithm": "SHA256", "other": "x",
        ]
        return try values.map { name, usual in
            let isChanged = name == changed
            var properties: [HTTPCookiePropertyKey: Any] = [
                .name: name,
                .value: isChanged ? value ?? usual : usual,
                .domain: isChanged ? domain : ".staging.standupless.dev",
                .path: "/",
            ]
            if let end = isChanged ? expires : 2_000 {
                properties[.expires] = date(end)
            }
            if !isChanged || isSecure {
                properties[.secure] = "TRUE"
            }
            return try #require(HTTPCookie(properties: properties))
        }
    }
}

/// Answers every request with a 200.
private struct StubTransport: ClientTransport {
    /// Called with each request.
    let onRequest: @Sendable (HTTPRequest) -> Void

    /// Notes the request.
    func send(
        _ request: HTTPRequest,
        body: HTTPBody?,
        baseURL: URL,
        operationID: String
    ) async throws -> (HTTPResponse, HTTPBody?) {
        onRequest(request)
        return (HTTPResponse(status: .ok), nil)
    }
}
