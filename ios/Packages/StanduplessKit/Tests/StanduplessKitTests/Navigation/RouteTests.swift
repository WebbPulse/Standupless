import Foundation
import StanduplessKit
import Testing

/// Covers which links and notifications lead into the app.
@Suite("Route")
struct RouteTests {
    /// The host of the build under test.
    private let host = "standupless.dev"

    /// Both kinds of address the server sends, and spellings that mean the same.
    @Test(
        "Reads places in the app",
        arguments: [
            ("/w/acme/issues/STUP-809", Route.issue(workspace: "acme", key: "STUP-809")),
            ("/w/acme/issues/stup-809", .issue(workspace: "acme", key: "STUP-809")),
            ("/w/acme/issues/STUP%2D809", .issue(workspace: "acme", key: "STUP-809")),
            ("/w/acme/issues/STUP-809?from=mail", .issue(workspace: "acme", key: "STUP-809")),
            ("/w/acme/issues/STUP-809/", .issue(workspace: "acme", key: "STUP-809")),
            ("/w/acme/inbox", .inbox(workspace: "acme", notification: nil)),
            ("/w/acme/inbox/?n=01M", .inbox(workspace: "acme", notification: "01M")),
            ("/w/acme/inbox?n=01MBA5HJ", .inbox(workspace: "acme", notification: "01MBA5HJ")),
            ("/w/acme/inbox?n=01%4DBA5HJ", .inbox(workspace: "acme", notification: "01MBA5HJ")),
            ("/w/acme/inbox?x=1&n=01M#top", .inbox(workspace: "acme", notification: "01M")),
        ]
    )
    func reads(path: String, route: Route) throws {
        #expect(Route(pushPath: path) == route)
        let url = try #require(URL(string: "https://\(host)\(path)"))
        #expect(Route(url: url, host: host) == route)
    }

    /// Everything else is ignored, wherever it comes from.
    @Test(
        "Ignores other paths",
        arguments: [
            "", "/", "/w", "/w/acme", "/w/acme/", "/w/acme/issues", "/w/acme/issues/",
            "/w/acme/issues/STUP-809//", "/w/acme/issues/STUP-809/edit", "/w/acme/inbox//",
            "//w/acme/inbox", "/w//inbox", "/W/acme/inbox", "/w/acme/Inbox",
            "/w/acme/settings", "/w/acme/settings/billing", "/pricing", "w/acme/inbox",
            "/w/ACME/inbox", "/w/ac/inbox", "/w/a%C3%A9me/inbox", "/w/a%CC%81cme/inbox",
            "/w/../inbox", "/w/%2E%2E%2E/inbox", "/w/acme%2Finbox", "/w/acme%2Fissues/STUP-1",
            "/w/acme/issues/..", "/w/acme/issues/%2E%2E", "/w/acme/issues/STUP-1%2F..%2Fx",
            "/w/acme/issues/STUP%252D809", "/w/acme/issues/STUP-1%00", "/w/acme/issues/STUP-1%0A",
            "/w/acme/issues/STUP-1%FF", "/w/acme/issues/STUP-%D9%A1", "/w/acme/issues/STUP-",
            "/w/acme/issues/-1", "/w/acme/issues/S-1", "/w/acme/issues/TOOLONGS-1",
            "/w/acme/issues/STUP-1234567890", "/w/acme/issues/STUP 1", "/w/acme/issues/STUP-1%",
            "/w/acme/inbox?n=", "/w/acme/inbox?n", "/w/acme/inbox?n=a&n=b",
            "/w/acme/inbox?n=a%2Fb", "/w/acme/inbox?n=a+b", "/w/acme/inbox?n=%3Cb%3E",
            "/w/acme/inbox?n=\(String(repeating: "a", count: 65))",
            "/w/\(String(repeating: "a", count: 41))/inbox",
        ]
    )
    func ignores(path: String) {
        #expect(Route(pushPath: path) == nil)
        if let url = URL(string: "https://\(host)\(path)") {
            #expect(Route(url: url, host: host) == nil)
        }
    }

    /// A link counts only on the build's own host, so staging cannot open production links.
    @Test(
        "Ignores other origins",
        arguments: [
            "http://standupless.dev", "https://staging.standupless.dev",
            "https://standupless.dev.evil.example", "https://evil.example",
            "https://standupless.dev@evil.example", "https://evil@standupless.dev",
            "https://evil:pw@standupless.dev", "https://standupless.dev:8443",
            "https://standupless.dev.", "standupless://standupless.dev", "file://", "",
        ]
    )
    func ignoresOrigin(origin: String) throws {
        let url = try #require(URL(string: "\(origin)/w/acme/inbox"))
        #expect(Route(url: url, host: host) == nil)
    }

    /// The host is not case sensitive, and the standard port may be written out.
    @Test("Accepts the same origin in other spellings")
    func acceptsOrigin() throws {
        let url = try #require(URL(string: "HTTPS://Standupless.DEV:443/w/acme/inbox"))
        #expect(Route(url: url, host: host) == .inbox(workspace: "acme", notification: nil))
    }

    /// A notification's path cannot name a server.
    @Test(
        "Ignores a full address in a notification",
        arguments: ["https://standupless.dev/w/acme/inbox", "//evil.example/w/acme/inbox"]
    )
    func ignoresAddress(path: String) {
        #expect(Route(pushPath: path) == nil)
    }
}
