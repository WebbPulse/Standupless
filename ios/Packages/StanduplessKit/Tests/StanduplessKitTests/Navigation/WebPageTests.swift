import Foundation
import StanduplessKit
import Testing

/// Covers the addresses of the pages the app leaves to the web.
@Suite("Web page")
struct WebPageTests {
    /// Every page carries the mark that hides purchases.
    @Test(
        "Makes each page's address",
        arguments: [
            (WebPage.initiatives, "initiatives"),
            (.roadmap, "roadmap"),
            (.settings, "settings"),
            (.project(id: "p1"), "projects/p1"),
            (.cycles(team: "STUP"), "team/STUP/cycles"),
            (.documents(team: "STUP"), "team/STUP/documents"),
        ]
    )
    func makesAddress(page: WebPage, path: String) {
        #expect(
            page.url(host: "standupless.dev", workspace: "acme")?.absoluteString
                == "https://standupless.dev/w/acme/\(path)?in-app=1"
        )
    }

    /// An odd identifier cannot change the rest of the address.
    @Test("Encodes identifiers")
    func encodes() {
        #expect(
            WebPage.project(id: "../billing?x#y").url(host: "standupless.dev", workspace: "acme")?
                .absoluteString
                == "https://standupless.dev/w/acme/projects/%2E%2E%2Fbilling%3Fx%23y?in-app=1"
        )
    }
}
