import StanduplessKit
import SwiftUI

/// The native Standupless app for iPhone and iPad.
@main
struct StanduplessApp: App {
    /// The app's state, or the reason this build cannot run.
    @State private var model = Result {
        AppModel(
            environment: try AppEnvironment(bundle: .main),
            clearWebData: WebPageData.clear
        )
    }

    /// The app's single window.
    var body: some Scene {
        WindowGroup {
            switch model {
            case .success(let model):
                RootView(model: model)
            case .failure(let error):
                ContentUnavailableView(
                    "This build is not set up correctly",
                    systemImage: "exclamationmark.triangle",
                    description: Text(error.localizedDescription)
                )
            }
        }
    }
}
