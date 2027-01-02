import StanduplessKit
import SwiftUI

/// A workspace: a sidebar next to the open screen on iPad, and one stack of screens on iPhone.
struct WorkspaceView: View {
    /// The account the workspace is shown for.
    let account: AccountModel

    /// The workspace.
    @Bindable var workspace: WorkspaceModel

    /// Signs the account out.
    let signOut: () -> Void

    /// Whether there is room for the sidebar and a screen at once.
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    /// The sidebar and the open screen.
    var body: some View {
        NavigationSplitView {
            SidebarView(account: account, workspace: workspace)
                .navigationTitle(workspace.workspace.name)
                .toolbar {
                    ToolbarItem(placement: .primaryAction) {
                        AccountMenu(account: account, workspaceID: workspace.id, signOut: signOut)
                    }
                }
        } detail: {
            if let block = workspace.workspace.block {
                ContentUnavailableView(
                    "You cannot open this workspace yet",
                    systemImage: "lock",
                    description: Text(block.message)
                )
            } else {
                NavigationStack(path: $workspace.path) {
                    DestinationView(workspace: workspace)
                        .navigationDestination(for: WorkspaceModel.Detail.self) { detail in
                            DetailView(detail: detail)
                        }
                }
            }
        }
        .onChange(of: horizontalSizeClass, initial: true) { _, sizeClass in
            if sizeClass == .regular, workspace.destination == nil {
                workspace.destination = .myIssues
            }
        }
        .sheet(item: $workspace.webPage) { page in
            if let url = workspace.url(of: page) {
                SafariView(url: url)
                    .ignoresSafeArea()
            }
        }
    }
}
