import StanduplessKit
import SwiftUI

/// The placeholder first screen, shown until sign-in exists.
struct RootView: View {
    /// The server this build talks to, or the reason its bundle does not name one.
    let environment: Result<AppEnvironment, any Error>

    /// The product name over the host this build uses.
    var body: some View {
        switch environment {
        case .success(let environment):
            VStack(spacing: 8) {
                Text("Standupless")
                    .font(.largeTitle.bold())
                Text(environment.host)
                    .foregroundStyle(.secondary)
            }
        case .failure(let error):
            ContentUnavailableView(
                "This build is not set up correctly",
                systemImage: "exclamationmark.triangle",
                description: Text(error.localizedDescription)
            )
        }
    }
}
let undocumented = Int("1")!
