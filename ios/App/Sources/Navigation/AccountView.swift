import StanduplessKit
import SwiftUI

/// The signed-in account: its workspace, or what stands in the way of showing one.
struct AccountView: View {
    /// The account.
    @Bindable var account: AccountModel

    /// Signs the account out.
    let signOut: () -> Void

    /// The screen for the account's state.
    var body: some View {
        content
            .task {
                await account.load()
            }
            .alert("Could not open the link", isPresented: $account.hasUnopenedLink) {
                Button("OK") {
                }
            } message: {
                Text("You may not be a member of its workspace, or it could not be checked.")
            }
    }

    /// The screen without the alert about links.
    @ViewBuilder private var content: some View {
        if let workspace = account.workspace {
            WorkspaceView(account: account, workspace: workspace, signOut: signOut)
                .id(ObjectIdentifier(workspace))
        } else if account.workspaces != nil {
            ContentUnavailableView {
                Label("No workspaces", systemImage: "square.stack")
            } description: {
                Text("You are not in a workspace yet. Ask a teammate to invite you.")
            } actions: {
                Button("Check again") {
                    Task {
                        await account.load()
                    }
                }
                Button("Sign out", action: signOut)
            }
        } else if let failure = account.failure {
            ContentUnavailableView {
                Label("Could not load your workspaces", systemImage: "wifi.exclamationmark")
            } description: {
                Text(failure.message)
            } actions: {
                Button("Try again") {
                    Task {
                        await account.load()
                    }
                }
                Button("Sign out", action: signOut)
            }
        } else {
            ProgressView()
        }
    }
}
