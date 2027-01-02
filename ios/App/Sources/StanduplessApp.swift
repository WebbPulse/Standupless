import StanduplessKit
import SwiftUI

/// The native Standupless app for iPhone and iPad.
@main
struct StanduplessApp: App {
    #if STAGING
        /// The app's state behind the staging gate, or the reason this build cannot run.
        @State private var model = Result {
            StagingGateModel(environment: try AppEnvironment(bundle: .main))
        }
    #else
        /// The app's state, or the reason this build cannot run.
        @State private var model = Result {
            AppModel(
                environment: try AppEnvironment(bundle: .main),
                clearWebData: WebPageData.clear
            )
        }
    #endif

    /// The app's single window.
    var body: some Scene {
        WindowGroup {
            switch model {
            case .success(let model):
                #if STAGING
                    StagingGateView(gate: model.gate) {
                        RootView(model: model.app)
                    }
                #else
                    RootView(model: model)
                #endif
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
