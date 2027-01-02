import StanduplessAPI
import Testing

/// Covers how the API address is derived from the web app host.
@Suite("API server")
struct APIServerTests {
    /// The API lives on the `api.` subdomain of each environment.
    @Test(
        "Uses the api subdomain of the app host",
        arguments: [
            ("standupless.dev", "https://api.standupless.dev"),
            ("staging.standupless.dev", "https://api.staging.standupless.dev"),
        ]
    )
    func usesAPISubdomain(appHost: String, expected: String) {
        #expect(APIServer(appHost: appHost)?.baseURL.absoluteString == expected)
    }

    /// Anything beyond a bare host would send requests somewhere unexpected.
    @Test(
        "Refuses anything but a bare host",
        arguments: ["", "standupless.dev/v1", "standupless.dev:8443", "user@example.com"]
    )
    func refusesOtherValues(appHost: String) {
        #expect(APIServer(appHost: appHost) == nil)
    }
}
