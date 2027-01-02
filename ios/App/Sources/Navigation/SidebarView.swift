import StanduplessKit
import SwiftUI

/// The places in a workspace.
struct SidebarView: View {
    /// The account, which a pull reloads along with the teams.
    let account: AccountModel

    /// The workspace.
    @Bindable var workspace: WorkspaceModel

    /// The list of places.
    var body: some View {
        List(selection: $workspace.destination) {
            if let block = workspace.workspace.block {
                Label(block.message, systemImage: "lock")
            } else {
                Section {
                    Label("My issues", systemImage: "person.crop.circle")
                        .tag(WorkspaceModel.Destination.myIssues)
                    Label("Inbox", systemImage: "tray")
                        .tag(WorkspaceModel.Destination.inbox)
                    Label("Projects", systemImage: "square.stack.3d.up")
                        .tag(WorkspaceModel.Destination.projects)
                }
                teams
                web
            }
        }
        .refreshable {
            await account.refresh()
        }
        .task(id: workspace.workspace.block) {
            if workspace.workspace.block == nil {
                await workspace.teams.load()
            }
        }
    }

    /// The teams, each of which opens its issues.
    private var teams: some View {
        Section("Teams") {
            if let failure = workspace.teams.failure {
                LoadFailureRow(failure: failure) {
                    await workspace.teams.load()
                }
            }
            if let teams = workspace.teams.value {
                if teams.isEmpty {
                    Text("No teams yet")
                        .foregroundStyle(.secondary)
                }
                ForEach(teams) { team in
                    Label(team.name, systemImage: "person.2")
                        .padding(.leading, team.isSubTeam ? 20 : 0)
                        .tag(WorkspaceModel.Destination.team(team.id))
                }
            } else if workspace.teams.failure == nil {
                ProgressView()
            }
        }
    }

    /// The pages the app leaves to the web.
    private var web: some View {
        Section {
            if workspace.workspace.hasInitiatives {
                WebPageButton("Initiatives", systemImage: "flag", page: .initiatives, in: workspace)
            }
            WebPageButton("Roadmap", systemImage: "map", page: .roadmap, in: workspace)
            WebPageButton("Settings", systemImage: "gearshape", page: .settings, in: workspace)
        } header: {
            Text("On the web")
        } footer: {
            Text("These open in a browser, which may ask you to sign in again.")
        }
    }
}
