import Foundation
import OpenAPIURLSession
import Testing

@testable import StanduplessAPI

/// Covers redirects, which the system follows without asking the middleware.
@Suite("Redirect guard", .serialized)
struct RedirectGuardTests {
    /// A redirect is followed on the API and refused anywhere else.
    @Test(
        "Follows redirects only within the API",
        arguments: [
            ("https://api.standupless.dev/moved", 200, 2),
            ("https://example.com/moved", 302, 1),
            ("http://api.standupless.dev/moved", 302, 1),
        ]
    )
    func followsOnlyWithinAPI(location: String, status: Int, requestCount: Int) async throws {
        RedirectingProtocol.reset(location: location)
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [RedirectingProtocol.self]
        let transport = URLSessionTransport(
            configuration: .init(
                session: .standupless(server: try .production(), configuration: configuration)
            )
        )
        let client = Client(
            server: try .production(),
            tokens: StubTokens(current: "token"),
            transport: transport
        )

        let output = try await client.listWorkspacesApiWorkspacesGet()

        switch output {
        case .ok:
            #expect(status == 200)
        case .undocumented(let code, _):
            #expect(code == status)
        default:
            Issue.record("Unexpected answer: \(output)")
        }
        #expect(RedirectingProtocol.requestCount == requestCount)
    }

    /// A shared cookie jar would mix the web sign-in's cookies into API calls.
    @Test("Keeps no cookies and no cache")
    func keepsNothing() throws {
        let configuration = URLSession.standupless(server: try .production()).configuration

        #expect(configuration.httpCookieStorage == nil)
        #expect(configuration.httpShouldSetCookies == false)
        #expect(configuration.urlCache == nil)
    }
}
