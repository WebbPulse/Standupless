import StanduplessKit
import SwiftUI

/// The native Standupless app for iPhone and iPad.
@main
struct StanduplessApp: App {
    /// The server this build talks to, or the reason its bundle does not name one.
    private let environment = Result { try AppEnvironment(bundle: .main) }

    /// The app's single window.
    var body: some Scene {
        WindowGroup {
            RootView(environment: environment)
        }
    }
}
