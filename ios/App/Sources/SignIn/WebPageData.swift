import SafariServices
import UIKit

/// What web pages opened in the app stored there, such as a web sign-in.
///
/// Safari keeps its own data, which an app cannot remove.
@MainActor
enum WebPageData {
    /// Removes it once no page is open, since an open page could store more.
    static func clear() async {
        while isPageOpen {
            try? await Task.sleep(for: .milliseconds(50))
        }
        await SFSafariViewController.DataStore.default.clearWebsiteData()
    }

    /// Whether a page is on screen, or still closing.
    private static var isPageOpen: Bool {
        UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .flatMap(\.windows)
            .compactMap(\.rootViewController)
            .contains(where: showsPage)
    }

    /// Looks for a page in a view controller and in everything it shows.
    ///
    /// - Parameter controller: The view controller.
    /// - Returns: Whether there is a page.
    private static func showsPage(_ controller: UIViewController) -> Bool {
        controller is SFSafariViewController
            || controller.children.contains(where: showsPage)
            || controller.presentedViewController.map(showsPage) ?? false
    }
}
