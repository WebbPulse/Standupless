import Foundation
import Observation
import StanduplessAPI

/// The signed-in account, with the workspace it is looking at.
@MainActor
@Observable
public final class AccountModel: Identifiable {
    /// Who is signed in and which workspaces they can switch to.
    struct Membership: Sendable {
        /// The person's identifier.
        let accountID: String

        /// The workspaces, in the server's order.
        let workspaces: [Workspace]
    }

    /// The sign-in's identifier.
    public nonisolated let id: UUID

    /// The sign-in.
    let session: SignedInSession

    /// The workspace on screen, or `nil` while there is none.
    public private(set) var workspace: WorkspaceModel?

    /// Whether the last link could not be opened, until the person has read so.
    public var hasUnopenedLink = false

    /// Loads who is signed in and their workspaces.
    private let membership: Loader<Membership>

    /// A link that waits for the workspaces to load.
    @ObservationIgnored private var pendingRoute: Route?

    /// Remembers the workspace for the next launch.
    @ObservationIgnored private let lastWorkspaces: LastWorkspaceStore

    /// The host the web app is served from.
    @ObservationIgnored private let host: String

    /// The workspaces to switch between, or `nil` until they have loaded.
    public var workspaces: [Workspace]? {
        membership.value?.workspaces
    }

    /// Why the workspaces could not be loaded, or `nil` when they could.
    public var failure: LoadFailure? {
        membership.failure
    }

    /// Creates the model of an account that nothing was loaded for yet.
    ///
    /// - Parameters:
    ///   - session: The sign-in.
    ///   - host: The host the web app is served from.
    ///   - lastWorkspaces: Remembers the workspace for the next launch.
    init(session: SignedInSession, host: String, lastWorkspaces: LastWorkspaceStore) {
        id = session.id
        self.session = session
        self.host = host
        self.lastWorkspaces = lastWorkspaces
        membership = Loader { [client = session.client] in
            async let account = client.readCurrentUserApiUsersMeGet().ok.body.json
            async let list = client.listWorkspacesApiWorkspacesGet().ok.body.json
            return try await Membership(
                accountID: account.id,
                workspaces: list.workspaces.map(Workspace.init)
            )
        }
    }

    /// Loads the workspaces and opens the one a link asked for, or else the last one used.
    public func load() async {
        await membership.load()
        guard let workspaces else {
            return
        }
        if let current = workspaces.first(where: { $0.id == workspace?.id }) {
            workspace?.workspace = current
        } else {
            workspace = nil
        }
        if let route = pendingRoute {
            pendingRoute = nil
            hasUnopenedLink = !follow(route)
        }
        if workspace == nil, let first = preferredWorkspace(of: workspaces) {
            show(first)
        }
    }

    /// Loads the workspaces and the sidebar's teams again.
    public func refresh() async {
        await load()
        await workspace?.teams.load()
    }

    /// Switches to another workspace and drops everything held for the one on screen.
    ///
    /// - Parameter id: The workspace to switch to.
    public func switchWorkspace(to id: String) {
        guard
            id != workspace?.id,
            let next = workspaces?.first(where: { $0.id == id }),
            let accountID = membership.value?.accountID
        else {
            return
        }
        lastWorkspaces[accountID] = id
        show(next)
    }

    /// Goes where a link leads, in another workspace if need be.
    ///
    /// The workspaces are loaded again when none answers to the link, since the person may have
    /// just joined one.
    ///
    /// - Parameter route: The place.
    func open(_ route: Route) async {
        guard workspaces != nil, follow(route) else {
            pendingRoute = route
            await load()
            return
        }
        pendingRoute = nil
    }

    /// Goes where a link leads if its workspace is known.
    ///
    /// - Parameter route: The place.
    /// - Returns: Whether the workspace is known.
    private func follow(_ route: Route) -> Bool {
        guard let target = workspaces?.answering(to: route.workspace) else {
            return false
        }
        switchWorkspace(to: target.id)
        workspace?.open(route)
        return true
    }

    /// Picks the workspace to start in.
    ///
    /// - Parameter workspaces: The account's workspaces.
    /// - Returns: The last one used, or else the first that accepts the sign-in.
    private func preferredWorkspace(of workspaces: [Workspace]) -> Workspace? {
        let lastID = membership.value.flatMap { lastWorkspaces[$0.accountID] }
        return workspaces.first { $0.id == lastID }
            ?? workspaces.first { $0.block == nil }
            ?? workspaces.first
    }

    /// Puts a workspace on screen with nothing loaded for it yet.
    ///
    /// - Parameter workspace: The workspace.
    private func show(_ workspace: Workspace) {
        self.workspace = WorkspaceModel(workspace: workspace, client: session.client, host: host)
    }
}
