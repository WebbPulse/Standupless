import SwiftUI

/// Stands in for a screen that is not built yet.
struct PlaceholderView: View {
    /// The screen's title.
    let title: String

    /// The name of the screen's symbol.
    let systemImage: String

    /// The placeholder.
    var body: some View {
        ContentUnavailableView(
            title,
            systemImage: systemImage,
            description: Text("This screen is not ready yet.")
        )
        .navigationTitle(title)
    }
}
