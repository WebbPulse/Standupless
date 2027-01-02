import AuthenticationServices
import StanduplessKit
import UIKit

/// Shows a page in the system's sign-in browser, which shares Safari's cookies.
@MainActor
final class SystemWebAuthenticator: WebAuthenticator {
    /// The session whose page is open. The system does not keep it.
    private var session: ASWebAuthenticationSession?

    /// Where the page is shown. The session does not keep it.
    private var anchor: WebAuthenticationAnchor?

    /// Opens the page over the window in use.
    func open(_ page: URL, returningTo scheme: String) async throws -> URL? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let active = scenes.first { $0.activationState == .foregroundActive }
        guard let window = active?.keyWindow else {
            throw SignInProblem.browserFailed
        }
        let (callbacks, continuation) = AsyncThrowingStream<URL, any Error>.makeStream()
        let session = ASWebAuthenticationSession(
            url: page,
            callbackURLScheme: scheme
        ) { @Sendable callback, error in
            if let callback {
                continuation.yield(callback)
            }
            continuation.finish(throwing: error)
        }
        let anchor = WebAuthenticationAnchor(window: window)
        session.presentationContextProvider = anchor
        session.prefersEphemeralWebBrowserSession = false
        self.session = session
        self.anchor = anchor
        defer {
            self.session = nil
            self.anchor = nil
        }
        if !session.start() {
            continuation.finish(throwing: SignInProblem.browserFailed)
        }
        do {
            for try await callback in callbacks {
                return callback
            }
        } catch ASWebAuthenticationSessionError.canceledLogin {
            return nil
        }
        session.cancel()
        throw SignInProblem.browserFailed
    }
}

/// Tells the system which window to show the page over.
@MainActor
private final class WebAuthenticationAnchor: NSObject {
    /// The window.
    private let window: UIWindow

    /// Creates the anchor.
    ///
    /// - Parameter window: The window to show the page over.
    init(window: UIWindow) {
        self.window = window
    }
}

extension WebAuthenticationAnchor: ASWebAuthenticationPresentationContextProviding {
    /// Answers the window.
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        window
    }
}
