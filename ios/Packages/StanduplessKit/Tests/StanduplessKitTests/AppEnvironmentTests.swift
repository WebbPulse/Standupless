import Foundation
import StanduplessKit
import Testing

/// Covers reading the build's environment from its `Info.plist`.
@Suite("App environment")
struct AppEnvironmentTests {
    /// Each build gets the host, scheme and API address it was configured with.
    @Test("Reads the host, scheme and API address")
    func readsConfiguredValues() throws {
        let environment = try AppEnvironment(info: [
            "StanduplessAppHost": "staging.standupless.dev",
            "StanduplessURLScheme": "standupless-staging",
        ])

        #expect(environment.host == "staging.standupless.dev")
        #expect(environment.urlScheme == "standupless-staging")
        #expect(
            environment.apiServer.baseURL.absoluteString == "https://api.staging.standupless.dev"
        )
    }

    /// A build setting that did not resolve leaves an empty string behind.
    @Test("Names the key that is missing or empty")
    func namesMissingKey() {
        #expect(throws: AppEnvironmentError.missingValue(key: "StanduplessAppHost")) {
            try AppEnvironment(info: ["StanduplessURLScheme": "standupless"])
        }
        #expect(throws: AppEnvironmentError.missingValue(key: "StanduplessURLScheme")) {
            try AppEnvironment(info: [
                "StanduplessAppHost": "standupless.dev",
                "StanduplessURLScheme": "",
            ])
        }
    }

    /// A URL in place of a host is a configuration mistake, not something to guess about.
    @Test("Refuses a host that is not a bare host name")
    func refusesInvalidHost() {
        #expect(throws: AppEnvironmentError.invalidHost("https://standupless.dev")) {
            try AppEnvironment(info: [
                "StanduplessAppHost": "https://standupless.dev",
                "StanduplessURLScheme": "standupless",
            ])
        }
    }

    /// The placeholder screen shows this text when a build is misconfigured.
    @Test("Describes what is wrong in a sentence")
    func describesErrors() {
        #expect(
            AppEnvironmentError.missingValue(key: "StanduplessAppHost").localizedDescription
                == "The app's Info.plist has no value for StanduplessAppHost."
        )
        #expect(
            AppEnvironmentError.invalidHost("a/b").localizedDescription
                == "\"a/b\" is not a valid host name."
        )
    }
}
