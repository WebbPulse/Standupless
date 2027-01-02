import SafariServices
import SwiftUI

/// A web page in the system's browser view, over the app.
struct SafariView: UIViewControllerRepresentable {
    /// The page's address.
    let url: URL

    /// Creates the browser view.
    func makeUIViewController(context: Context) -> SFSafariViewController {
        SFSafariViewController(url: url)
    }

    /// Does nothing, since the address of an open page does not change.
    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {
    }
}
