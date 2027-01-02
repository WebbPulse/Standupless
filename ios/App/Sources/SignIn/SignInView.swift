import AuthenticationServices
import StanduplessKit
import SwiftUI

/// The sign-in screen.
struct SignInView: View {
    /// Called with the session of somebody who just signed in.
    private let onSignedIn: (SignedInSession) -> Void

    /// Signs in and remembers what went wrong.
    @State private var model: SignInModel

    /// Signs in through the browser, unless the build does not say where to.
    @State private var browser: BrowserSignInFlow?

    /// Shows the system's passkey sheet.
    @Environment(\.authorizationController)
    private var authorizationController

    /// Creates the screen.
    ///
    /// - Parameters:
    ///   - services: What a new session runs on.
    ///   - onSignedIn: Called with the session of somebody who just signed in.
    init(
        services: SessionServices,
        onSignedIn: @escaping (SignedInSession) -> Void
    ) {
        let browser = (try? AppEnvironment(bundle: .main)).map {
            BrowserSignInFlow(
                environment: $0,
                web: SystemWebAuthenticator(),
                send: services.api.send
            )
        }
        _browser = State(initialValue: browser)
        _model = State(
            initialValue: SignInModel(
                services: services,
                browser: browser?.signIn
            )
        )
        self.onSignedIn = onSignedIn
    }

    /// The product's name over the ways to sign in.
    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                Text("Standupless")
                    .font(.largeTitle.bold())
                    .accessibilityAddTraits(.isHeader)
                if let problem = model.problem {
                    Label(problem.message, systemImage: "exclamationmark.circle")
                        .foregroundStyle(.red)
                }
                actions
                    .disabled(model.isWorking)
                if model.isWorking {
                    ProgressView()
                }
                Text(hint)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .multilineTextAlignment(.center)
            .frame(maxWidth: 360)
            .padding()
            .frame(maxWidth: .infinity)
        }
        .defaultScrollAnchor(.center)
        .task { browser?.discardLeftover() }
    }

    /// The buttons that work right now.
    @ViewBuilder private var actions: some View {
        if model.problem == .notSaved {
            button("Try again") { model.saveAgain() }
                .buttonStyle(.borderedProminent)
        } else {
            button("Sign in with a passkey") {
                await model.signInWithPasskey(
                    SystemPasskeyAuthorizer(controller: authorizationController)
                )
            }
            .buttonStyle(.borderedProminent)
            if model.offersBrowser {
                button("Sign in with your browser") { await model.signInWithBrowser() }
                    .buttonStyle(.bordered)
            }
        }
    }

    /// What to do without a passkey.
    private var hint: String {
        model.offersBrowser
            ? "No passkey? Use your browser instead."
            : "This version signs in with a passkey only. "
                + "You can add one to your account at \(model.host)."
    }

    /// Makes a wide button that signs in.
    ///
    /// - Parameters:
    ///   - title: The button's label.
    ///   - signIn: Signs in and answers the session, if there is one.
    /// - Returns: The button.
    private func button(
        _ title: LocalizedStringKey,
        signIn: @escaping @MainActor () async -> SignedInSession?
    ) -> some View {
        Button {
            Task {
                if let session = await signIn() {
                    onSignedIn(session)
                }
            }
        } label: {
            Text(title)
                .frame(maxWidth: .infinity)
        }
        .controlSize(.large)
    }
}

extension SignInProblem {
    /// What the person is told.
    fileprivate var message: LocalizedStringKey {
        switch self {
        case .offline:
            "Standupless could not be reached. Check your connection and try again."
        case .serverBusy:
            "Standupless could not answer. Try again in a few minutes."
        case .passkeyNotAccepted:
            "That passkey did not work."
        case .secondFactorNeeded:
            "This account needs a second step that the app does not support yet."
        case .browserFailed:
            "The browser sign-in did not finish. Try again."
        case .browserExpired:
            "That browser sign-in expired or was already used. Start again."
        case .notSaved:
            "You are signed in, but this device could not save it. Try again."
        }
    }
}
