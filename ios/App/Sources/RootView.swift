import StanduplessKit
import SwiftUI

/// The app's first view, which shows sign-in or the signed-in account.
struct RootView: View {
    /// The app's state.
    let model: AppModel

    /// Whether the app is in use, as opposed to in the background.
    @Environment(\.scenePhase) private var scenePhase

    /// The screen for the app's state.
    var body: some View {
        content
            .onChange(of: scenePhase, initial: true) { _, scenePhase in
                if scenePhase == .active {
                    model.start()
                }
            }
            .onOpenURL { url in
                Task {
                    await model.open(url)
                }
            }
    }

    /// The screen without its event handlers.
    @ViewBuilder private var content: some View {
        switch model.phase {
        case .starting, .signingOut:
            ProgressView()
        case .unreadable:
            ContentUnavailableView {
                Label("Could not open your sign-in", systemImage: "lock")
            } description: {
                Text("You may still be signed in. Unlock your device and try again.")
            } actions: {
                Button("Try again") {
                    model.start()
                }
            }
        case .signedOut where model.leftoverSession != nil:
            ContentUnavailableView {
                Label("Sign-out did not finish", systemImage: "exclamationmark.triangle")
            } description: {
                Text("Your sign-in could not be removed from this device.")
            } actions: {
                Button("Try again") {
                    model.removeLeftoverSession()
                }
            }
        case .signedOut:
            SignInView(services: model.services) { session in
                model.signedIn(session)
            }
        case .signedIn(let account):
            AccountView(account: account) {
                Task {
                    await model.signOut()
                }
            }
            .id(account.id)
        }
    }
}
