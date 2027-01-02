import Foundation
import Observation
import StanduplessAPI

/// Everything the app holds for the workspace on screen.
///
/// A switch makes a new one and drops the old one whole. An answer that arrives late then lands
/// in an object that nothing shows, so data of one workspace can never appear in another. Screens
/// must keep what they load in here or in something this owns.
@MainActor
@Observable
public final class WorkspaceModel {
    /// A row of the sidebar that opens a screen.
    public enum Destination: Hashable, Sendable {
        /// The issues assigned to the person.
        case myIssues

        /// The person's notifications.
        case inbox

        /// The workspace's projects.
        case projects

        /// A team's issues, by the team's identifier.
        case team(String)
    }

    /// A screen on top of the one the sidebar opened.
    public enum Detail: Hashable, Sendable {
        /// One issue, by its key.
        case issue(key: String)
    }

    /// The workspace's identifier.
    public let id: String

    /// The workspace, as the server last described it.
    public internal(set) var workspace: Workspace

    /// The account's client.
    public let client: Client

    /// The teams in the sidebar.
    public let teams: Loader<[Team]>

    /// The read-only list of projects.
    public let projects: Loader<[Project]>

    /// The sidebar row whose screen is open. Another choice closes the screens on top of it.
    public var destination: Destination? {
        didSet {
            if destination != oldValue {
                path = []
                notification = nil
            }
        }
    }

    /// The screens on top of the one the sidebar opened.
    public var path: [Detail] = []

    /// The notification to show in the inbox, if a link named one.
    public private(set) var notification: String?

    /// The web page that is open over the app.
    public var webPage: WebPage?

    /// The host the web app is served from.
    private let host: String

    /// Creates the model of a workspace that nothing was loaded for yet.
    ///
    /// - Parameters:
    ///   - workspace: The workspace.
    ///   - client: The account's client.
    ///   - host: The host the web app is served from.
    init(workspace: Workspace, client: Client, host: String) {
        let id = workspace.id
        self.id = id
        self.workspace = workspace
        self.client = client
        self.host = host
        teams = Loader {
            try await Team.sidebar(
                client.listTeamsApiWorkspacesWorkspaceIdTeamsGet(path: .init(workspaceId: id))
                    .ok.body.json.teams
            )
        }
        projects = Loader {
            try await Project.all(in: id, client: client)
        }
    }

    /// Makes the address of a web page about this workspace.
    ///
    /// - Parameter page: The page.
    /// - Returns: The address, or `nil` when it cannot be made.
    public func url(of page: WebPage) -> URL? {
        page.url(host: host, workspace: workspace.slug)
    }

    /// Goes where a link into this workspace leads.
    ///
    /// - Parameter route: The place, which must be in this workspace.
    func open(_ route: Route) {
        webPage = nil
        switch route {
        case .issue(_, let key):
            destination = destination ?? .myIssues
            path = [.issue(key: key)]
        case .inbox(_, let notification):
            destination = .inbox
            path = []
            self.notification = notification
        }
    }
}
