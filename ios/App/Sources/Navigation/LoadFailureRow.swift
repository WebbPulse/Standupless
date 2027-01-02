import StanduplessKit
import SwiftUI

/// A row that says a list could not be loaded and offers to try again.
struct LoadFailureRow: View {
    /// What went wrong.
    let failure: LoadFailure

    /// Loads the list again.
    let retry: () async -> Void

    /// The message and the button.
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(failure.message)
                .foregroundStyle(.secondary)
            Button("Try again") {
                Task {
                    await retry()
                }
            }
        }
    }
}
