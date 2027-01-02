import StanduplessKit
import SwiftUI

/// The sign-in screen, which has no way to sign in yet.
struct SignInView: View {
    /// What a new session runs on.
    let services: SessionServices

    /// Called with the session of somebody who just signed in.
    let onSignedIn: (SignedInSession) -> Void

    /// The product's name over a note.
    var body: some View {
        ContentUnavailableView(
            "Standupless",
            systemImage: "person.crop.circle",
            description: Text("Sign-in is not available in this build yet.")
        )
    }
}
