import StanduplessKit
import SwiftUI

/// The menu that switches workspaces and signs out.
struct AccountMenu: View {
    /// The account.
    let account: AccountModel

    /// The workspace on screen.
    let workspaceID: String

    /// Signs the account out.
    let signOut: () -> Void

    /// The menu.
    var body: some View {
        Menu {
            Picker("Workspace", selection: selection) {
                ForEach(account.workspaces ?? []) { workspace in
                    Text(workspace.name)
                        .tag(workspace.id)
                }
            }
            .pickerStyle(.inline)
            Button(
                "Sign out",
                systemImage: "rectangle.portrait.and.arrow.right",
                role: .destructive,
                action: signOut
            )
        } label: {
            Label("Workspaces and account", systemImage: "ellipsis.circle")
        }
    }

    /// The workspace on screen, which switches when it is set.
    private var selection: Binding<String> {
        Binding {
            workspaceID
        } set: { id in
            account.switchWorkspace(to: id)
        }
    }
}
