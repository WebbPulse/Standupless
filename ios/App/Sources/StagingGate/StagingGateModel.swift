import StanduplessAPI
import StanduplessKit

/// The app's state in a staging build, with every API call going through the staging gate.
@MainActor
struct StagingGateModel {
    /// The gate.
    let gate: StagingGate

    /// The app's own state.
    let app: AppModel

    /// Creates both for the environment a build is made for.
    ///
    /// - Parameter environment: The build's environment.
    init(environment: AppEnvironment) {
        let server = environment.apiServer
        let gate = StagingGate(host: environment.host, server: server)
        self.gate = gate
        let api = SessionAPI(
            server: server,
            send: gate.sending(through: SessionAPI(server: server).send)
        )
        app = AppModel(
            host: environment.host,
            api: api,
            vault: InstallBoundVault(KeychainSessionVault(environment: environment), api: api),
            transport: gate.sending(through: Client.networkTransport(server: server)),
            clearWebData: WebPageData.clear
        )
    }
}
