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

        /// Nobody is signed in.
        case signedOut

        /// Somebody is signed in.
        case signedIn(SignedInSession)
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

    /// Refreshes and ends sessions on the server.
    @ObservationIgnored private let api: SessionAPI

    /// Where the session is kept between launches.
    @ObservationIgnored private let vault: any SessionVault

    /// Sends the API requests, or `nil` to use the network.
    @ObservationIgnored private let transport: (any ClientTransport)?

    /// The sessions that ended since the launch.
    @ObservationIgnored private var endedSessions: Set<UUID> = []

    /// Creates the model of an app that has not read its saved session yet.
    ///
    /// - Parameters:
    ///   - api: Refreshes and ends sessions on the server.
    ///   - vault: Where the session is kept between launches.
    ///   - transport: What sends the API requests. Leave it out to use the network.
    public init(
        api: SessionAPI,
        vault: any SessionVault,
        transport: (any ClientTransport)? = nil
    ) {
        self.api = api
        self.vault = vault
        self.transport = transport
    }

    /// Creates the model for the environment a build is made for.
    ///
    /// - Parameter environment: The build's environment.
    public convenience init(environment: AppEnvironment) {
        self.init(
            api: SessionAPI(server: environment.apiServer),
            vault: KeychainSessionVault(environment: environment)
        )
    }

    /// Picks up the session from the last launch. It does nothing once that has worked.
    public func start() {
        switch phase {
        case .starting, .unreadable:
            break
        case .signedOut, .signedIn:
            return
        }
        do {
            if let session = try SignedInSession.restore(services: services) {
                phase = .signedIn(session)
            } else {
                phase = .signedOut
            }
        } catch {
            phase = .unreadable
        }
    }

    /// Shows the account that just signed in.
    ///
    /// - Parameter session: The new session, started with ``services``.
    public func signedIn(_ session: SignedInSession) {
        guard !endedSessions.contains(session.id) else {
            return
        }
        leftoverSession = nil
        phase = .signedIn(session)
    }

    /// Signs out the account on screen. Sign-in shows at once, whatever the network does.
    public func signOut() async {
        guard case .signedIn(let session) = phase else {
            return
        }
        do {
            try await session.signOut(push: nil)
        } catch {
            noteLeftover(session.id)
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

    /// Remembers a session that may still be stored, unless somebody signed in meanwhile, which
    /// replaced it.
    ///
    /// - Parameter id: The session.
    private func noteLeftover(_ id: UUID) {
        if case .signedOut = phase {
            leftoverSession = id
        }
    }

    /// Shows sign-in when the session on screen is over, and ignores the end of any other.
    ///
    /// - Parameter id: The session that is over.
    private func sessionEnded(_ id: UUID) {
        endedSessions.insert(id)
        if case .signedIn(let session) = phase, session.id == id {
            phase = .signedOut
        }
    }
}
