import StanduplessKit
import SwiftUI

/// A screen on top of the one the sidebar opened.
struct DetailView: View {
    /// What the screen shows.
    let detail: WorkspaceModel.Detail

    /// The screen.
    var body: some View {
        switch detail {
        case .issue(let key):
            PlaceholderView(title: key, systemImage: "circle.dashed")
        }
    }
}
