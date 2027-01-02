import StanduplessKit
import SwiftUI

/// The read-only list of a workspace's projects, each of which opens on the web.
struct ProjectsView: View {
    /// The workspace.
    let workspace: WorkspaceModel

    /// The list.
    var body: some View {
        List {
            if let failure = workspace.projects.failure {
                LoadFailureRow(failure: failure) {
                    await workspace.projects.load()
                }
            }
            ForEach(workspace.projects.value ?? []) { project in
                Button {
                    workspace.webPage = .project(id: project.id)
                } label: {
                    LabeledContent(project.name, value: project.status)
                }
            }
        }
        .overlay {
            if workspace.projects.failure == nil {
                if workspace.projects.value == nil {
                    ProgressView()
                } else if workspace.projects.value?.isEmpty == true {
                    ContentUnavailableView("No projects", systemImage: "square.stack.3d.up")
                }
            }
        }
        .navigationTitle("Projects")
        .refreshable {
            await workspace.projects.load()
        }
        .task {
            await workspace.projects.load()
        }
    }
}
