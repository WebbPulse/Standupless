import Foundation
import Observation
import OpenAPIRuntime
import StanduplessAPI

/// Decides what the whole app shows: sign-in, or the signed-in account.
@MainActor
@Observable
public final class AppModel {
    /// What the app shows.
    public enum Phase {
        /// The saved session has not been read yet.
        case starting

        /// The saved session cannot be read now, which does not mean signed out.
        case unreadable

        /// Nobody is signed in, and what web pages stored in the app is still being removed.
        case signingOut

        /// Nobody is signed in, and sign-in can show.
        case signedOut

        /// Somebody is signed in.
        case signedIn(AccountModel)
    }

    /// What the app shows now.
    public private(set) var phase = Phase.starting

    /// What every session of this app runs on. Sign-in starts its session with these.
    @ObservationIgnored public private(set) lazy var services = SessionServices(
        api: api,
        vault: vault,
        transport: transport
    ) { [weak self] id in
        await self?.sessionEnded(id)
    }

    /// A session that is over but may still be stored on the device.
    public private(set) var leftoverSession: UUID?

    /// The host the web app is served from, and the only one whose links open in the app.
    @ObservationIgnored private let host: String

    /// Refreshes and ends sessions on the server.
    @ObservationIgnored private let api: SessionAPI

    /// Where the session is kept between launches.
    @ObservationIgnored private let vault: any SessionVault

    /// Sends the API requests, or `nil` to use the network.
    @ObservationIgnored private let transport: (any ClientTransport)?

    /// Removes what web pages stored in the app, such as a web sign-in.
    @ObservationIgnored private let clearWebData: @MainActor () async -> Void

    /// Remembers the last workspace of each account.
    @ObservationIgnored private let lastWorkspaces: LastWorkspaceStore

    /// A link that waits for somebody to be signed in.
    @ObservationIgnored private var pendingRoute: Route?

    /// A session that waits for the last account's web data to be gone.
    @ObservationIgnored private var waitingSession: SignedInSession?

    /// The sessions that ended since the launch.
    @ObservationIgnored private var endedSessions: Set<UUID> = []

    /// Creates the model of an app that has not read its saved session yet.
    ///
    /// - Parameters:
    ///   - host: The host the web app is served from.
    ///   - api: Refreshes and ends sessions on the server.
    ///   - vault: Where the session is kept between launches.
    ///   - transport: What sends the API requests. Leave it out to use the network.
    ///   - defaults: Where the last workspace of each account is remembered.
    ///   - clearWebData: Waits until the app's web pages are closed and removes what they stored.
    ///     Sign-in shows once it returns.
    public init(
        host: String,
        api: SessionAPI,
        vault: any SessionVault,
        transport: (any ClientTransport)? = nil,
        defaults: UserDefaults = .standard,
        clearWebData: @escaping @MainActor () async -> Void
    ) {
        self.host = host
        self.api = api
        self.vault = vault
        self.transport = transport
        self.clearWebData = clearWebData
        lastWorkspaces = LastWorkspaceStore(defaults: defaults)
    }

    /// Creates the model for the environment a build is made for.
    ///
    /// - Parameters:
    ///   - environment: The build's environment.
    ///   - clearWebData: Waits until the app's web pages are closed and removes what they stored.
    public convenience init(
        environment: AppEnvironment,
        clearWebData: @escaping @MainActor () async -> Void
    ) {
        self.init(
            host: environment.host,
            api: SessionAPI(server: environment.apiServer),
            vault: InstallBoundVault(
                KeychainSessionVault(environment: environment),
                api: SessionAPI(server: environment.apiServer)
            ),
            clearWebData: clearWebData
        )
    }

    /// Picks up the session from the last launch. It does nothing once that has worked.
    public func start() {
        switch phase {
        case .starting, .unreadable:
            break
        case .signingOut, .signedOut, .signedIn:
            return
        }
        do {
            if let session = try SignedInSession.restore(services: services) {
                show(session)
            } else {
                offerSignIn()
            }
        } catch {
            phase = .unreadable
        }
    }

    /// Shows the account that just signed in, once the last account's web data is gone.
    ///
    /// - Parameter session: The new session, started with ``services``.
    public func signedIn(_ session: SignedInSession) {
        guard !endedSessions.contains(session.id) else {
            return
        }
        leftoverSession = nil
        if case .signingOut = phase {
            waitingSession = session
        } else {
            show(session)
        }
    }

    /// Opens a universal link. A link that leads nowhere in this app is ignored.
    ///
    /// - Parameter url: The link.
    public func open(_ url: URL) async {
        await open(Route(url: url, host: host))
    }

    /// Opens what a tapped notification is about. A path that leads nowhere is ignored.
    ///
    /// - Parameter pushPath: The path in the notification's payload.
    public func open(pushPath: String) async {
        await open(Route(pushPath: pushPath))
    }

    /// Signs out the account on screen. Its screens close at once, whatever the network does.
    public func signOut() async {
        guard case .signedIn(let account) = phase else {
            return
        }
        do {
            try await account.session.signOut(push: nil)
        } catch {
            noteLeftover(account.id)
        }
    }

    /// Tries again to remove a session that could not be removed at sign-out.
    public func removeLeftoverSession() {
        guard let id = leftoverSession else {
            return
        }
        leftoverSession = nil
        do {
            try vault.remove(id)
        } catch {
            leftoverSession = id
        }
    }

    /// Opens a place now, or keeps it until somebody is signed in.
    ///
    /// - Parameter route: The place, or `nil` to do nothing.
    private func open(_ route: Route?) async {
        guard let route else {
            return
        }
        if case .signedIn(let account) = phase {
            await account.open(route)
        } else {
            pendingRoute = route
        }
    }

    /// Shows an account, and hands it the link that waited for it.
    ///
    /// - Parameter session: The account's sign-in.
    private func show(_ session: SignedInSession) {
        let account = AccountModel(session: session, host: host, lastWorkspaces: lastWorkspaces)
        phase = .signedIn(account)
        if let route = pendingRoute {
            pendingRoute = nil
            Task {
                await account.open(route)
            }
        }
    }

    /// Remembers a session that may still be stored, unless somebody signed in meanwhile, which
    /// replaced it.
    ///
    /// - Parameter id: The session.
    private func noteLeftover(_ id: UUID) {
        switch phase {
        case .signingOut where waitingSession == nil, .signedOut:
            leftoverSession = id
        case .starting, .unreadable, .signingOut, .signedIn:
            break
        }
    }

    /// Closes every screen, and shows sign-in once the last account's web data is gone.
    ///
    /// There is no time limit: the next account could otherwise open the last one's web sign-in.
    private func offerSignIn() {
        phase = .signingOut
        Task {
            await clearWebData()
            phase = .signedOut
            if let session = waitingSession {
                waitingSession = nil
                signedIn(session)
            }
        }
    }

    /// Leads to sign-in when the session on screen is over, and ignores the end of any other.
    ///
    /// - Parameter id: The session that is over.
    private func sessionEnded(_ id: UUID) {
        endedSessions.insert(id)
        if case .signedIn(let account) = phase, account.id == id {
            offerSignIn()
        }
    }
}
