import StanduplessKit
import SwiftUI

/// The screen a sidebar row opens.
struct DestinationView: View {
    /// The workspace.
    let workspace: WorkspaceModel

    /// The screen.
    var body: some View {
        switch workspace.destination {
        case .myIssues:
            PlaceholderView(title: "My issues", systemImage: "person.crop.circle")
        case .inbox:
            PlaceholderView(title: "Inbox", systemImage: "tray")
        case .projects:
            ProjectsView(workspace: workspace)
        case .team(let id):
            teamIssues(workspace.teams.value?.first { $0.id == id })
        case nil:
            ContentUnavailableView("Choose a place in the sidebar", systemImage: "sidebar.left")
        }
    }

    /// A team's issues, with the ways to the team's pages on the web.
    ///
    /// - Parameter team: The team, or `nil` when it is no longer listed.
    /// - Returns: The screen.
    private func teamIssues(_ team: Team?) -> some View {
        PlaceholderView(title: team?.name ?? "Team", systemImage: "person.2")
            .toolbar {
                if let team {
                    Menu("On the web", systemImage: "safari") {
                        WebPageButton(
                            "Cycles",
                            systemImage: "arrow.triangle.2.circlepath",
                            page: .cycles(team: team.keyPrefix),
                            in: workspace
                        )
                        if workspace.workspace.hasDocuments {
                            WebPageButton(
                                "Documents",
                                systemImage: "doc.text",
                                page: .documents(team: team.keyPrefix),
                                in: workspace
                            )
                        }
                    }
                }
            }
    }
}
