import StanduplessKit
import SwiftUI

/// A button that opens a web page over the app.
struct WebPageButton: View {
    /// The button's title.
    private let title: String

    /// The name of the button's symbol.
    private let systemImage: String

    /// The page to open.
    private let page: WebPage

    /// The workspace the page is about.
    private let workspace: WorkspaceModel

    /// Creates the button.
    ///
    /// - Parameters:
    ///   - title: The button's title.
    ///   - systemImage: The name of the button's symbol.
    ///   - page: The page to open.
    ///   - workspace: The workspace the page is about.
    init(_ title: String, systemImage: String, page: WebPage, in workspace: WorkspaceModel) {
        self.title = title
        self.systemImage = systemImage
        self.page = page
        self.workspace = workspace
    }

    /// The button.
    var body: some View {
        Button(title, systemImage: systemImage) {
            workspace.webPage = page
        }
    }
}
