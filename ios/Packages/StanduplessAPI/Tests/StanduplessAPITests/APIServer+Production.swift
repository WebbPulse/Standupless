import StanduplessAPI
import Testing

extension APIServer {
    /// The production API, which the tests pretend to call.
    static func production() throws -> APIServer {
        try #require(APIServer(appHost: "standupless.dev"))
    }
}
