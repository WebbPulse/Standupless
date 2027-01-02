import StanduplessAPI
import StanduplessKit
import SwiftUI

/// The app's own screens on sample data, for taking screenshots.
///
/// It is a separate app, so the Standupless app contains neither the sample data nor a way to
/// turn it on.
@main
struct ScreenshotsApp: App {
    /// The app's state on sample data.
    @State private var model = Self.makeModel(
        isSignedIn: ProcessInfo.processInfo.environment["SCREENSHOT_SIGNED_OUT"] == nil
    )

    /// The app's single window.
    var body: some Scene {
        WindowGroup {
            if let model {
                RootView(model: model)
            } else {
                Text("The sample data is not valid")
            }
        }
    }

    /// Makes the state of an app that never uses the network or the Keychain.
    ///
    /// - Parameter isSignedIn: Whether somebody is signed in at launch.
    /// - Returns: The state, or `nil` when the sample data is not valid.
    private static func makeModel(isSignedIn: Bool) -> AppModel? {
        let host = "screenshots.invalid"
        let suite = "screenshots"
        guard
            let server = APIServer(appHost: host),
            let token = RefreshToken(cookie: "wp_refresh=sample"),
            let defaults = UserDefaults(suiteName: suite),
            let backend = try? SampleBackend()
        else {
            return nil
        }
        defaults.removePersistentDomain(forName: suite)
        return AppModel(
            host: host,
            api: SessionAPI(server: server) { try SampleBackend.answerSignIn($0) },
            vault: SampleVault(session: isSignedIn ? StoredSession(refreshToken: token) : nil),
            transport: backend,
            defaults: defaults
        )
    }
}
