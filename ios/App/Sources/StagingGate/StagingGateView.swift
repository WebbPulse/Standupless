import SwiftUI
import WebKit

/// Shows the staging gate's own sign-in page until the gate is open, and then the app.
///
/// When the gate closes again, its page covers the app. The app stays in place underneath, so that
/// a sign-in that is under way cannot finish next to a second one.
///
/// The person signs in to the gate themselves. The app only reads the cookies it gets for that.
struct StagingGateView<Content: View>: View {
    /// The gate.
    private let gate: StagingGate

    /// The app behind the gate.
    private let content: Content

    /// Keeps the gate's cookies between launches, until they expire.
    @State private var store = WKWebsiteDataStore.default()

    /// Whether the cookies of the last launch were looked at.
    @State private var isReady = false

    /// Whether the gate was open since the launch.
    @State private var hasOpened = false

    /// When the gate closes, or `nil` while it is closed.
    @State private var closes: Date?

    /// Creates the view.
    ///
    /// - Parameters:
    ///   - gate: The gate.
    ///   - content: The app behind the gate.
    init(gate: StagingGate, @ViewBuilder content: () -> Content) {
        self.gate = gate
        self.content = content()
    }

    /// The app, under the gate's page while the gate is closed.
    var body: some View {
        ZStack {
            if hasOpened {
                content
                    .disabled(closes == nil)
                    .accessibilityHidden(closes == nil)
            }
            if closes == nil {
                Color(uiColor: .systemBackground)
                    .ignoresSafeArea()
                if isReady, let page = gate.signInPage {
                    StagingGateWebView(page: page, store: store, onCookies: open)
                        .ignoresSafeArea(edges: .bottom)
                } else {
                    ProgressView()
                }
            }
        }
        .task {
            open(await store.httpCookieStore.allCookies())
            isReady = true
        }
        .task(id: closes) {
            guard let closes else {
                return
            }
            try? await Task.sleep(for: .seconds(max(0, closes.timeIntervalSinceNow) + 1))
            if !Task.isCancelled {
                open(await store.httpCookieStore.allCookies())
            }
        }
    }

    /// Opens or closes the gate by what the browser holds.
    ///
    /// - Parameter cookies: The browser's cookies.
    private func open(_ cookies: [HTTPCookie]) {
        closes = gate.open(with: cookies)
        hasOpened = hasOpened || closes != nil
    }
}

/// The web view that shows the gate's page.
private struct StagingGateWebView: UIViewRepresentable {
    /// The page to show first.
    let page: URL

    /// Where the page's cookies go.
    let store: WKWebsiteDataStore

    /// Called with every cookie whenever one changes.
    let onCookies: ([HTTPCookie]) -> Void

    /// Creates what watches the cookies.
    func makeCoordinator() -> StagingGateCookieObserver {
        StagingGateCookieObserver(onCookies: onCookies)
    }

    /// Opens the page.
    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = store
        store.httpCookieStore.add(context.coordinator)
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.load(URLRequest(url: page))
        return view
    }

    /// Does nothing, because the page never changes.
    func updateUIView(_ view: WKWebView, context: Context) {}

    /// Stops watching the cookies.
    static func dismantleUIView(_ view: WKWebView, coordinator: StagingGateCookieObserver) {
        view.configuration.websiteDataStore.httpCookieStore.remove(coordinator)
    }
}

/// Watches the cookies of the gate's page.
@MainActor
private final class StagingGateCookieObserver: NSObject, WKHTTPCookieStoreObserver {
    /// Called with every cookie whenever one changes.
    private let onCookies: ([HTTPCookie]) -> Void

    /// Creates the observer.
    ///
    /// - Parameter onCookies: Called with every cookie whenever one changes.
    init(onCookies: @escaping ([HTTPCookie]) -> Void) {
        self.onCookies = onCookies
    }

    /// Reads the cookies again.
    func cookiesDidChange(in cookieStore: WKHTTPCookieStore) {
        Task {
            onCookies(await cookieStore.allCookies())
        }
    }
}
