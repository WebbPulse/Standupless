import StanduplessAPI

/// A project in the read-only list.
public struct Project: Equatable, Identifiable, Sendable {
    /// The project's identifier.
    public let id: String

    /// The project's name.
    public let name: String

    /// The project's status, in words.
    public let status: String

    /// Takes what the list needs from the API's project.
    ///
    /// - Parameter project: The API's project.
    init(_ project: Components.Schemas.ProjectRead) {
        id = project.projectId
        name = project.name
        status =
            switch project.status {
            case .backlog: "Backlog"
            case .planned: "Planned"
            case .inProgress: "In progress"
            case .paused: "Paused"
            case .completed: "Completed"
            case .canceled: "Canceled"
            }
    }

    /// Reads every page of a workspace's projects.
    ///
    /// - Parameters:
    ///   - workspaceID: The workspace.
    ///   - client: The account's client.
    /// - Returns: The projects in the server's order, each one once.
    /// - Throws: The client's error when a page could not be read.
    static func all(in workspaceID: String, client: Client) async throws -> [Self] {
        var projects: [Self] = []
        var known: Set<String> = []
        var cursor: String?
        repeat {
            let page = try await client.listProjectsApiWorkspacesWorkspaceIdProjectsGet(
                path: .init(workspaceId: workspaceID),
                query: .init(cursor: cursor, limit: 100)
            ).ok.body.json
            projects += page.projects.map(Self.init).filter { known.insert($0.id).inserted }
            cursor = page.nextCursor == cursor ? nil : page.nextCursor
        } while cursor != nil
        return projects
    }
}
