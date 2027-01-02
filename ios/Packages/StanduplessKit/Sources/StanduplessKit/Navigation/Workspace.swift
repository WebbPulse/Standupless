import StanduplessAPI

/// A workspace the person can switch to.
public struct Workspace: Equatable, Identifiable, Sendable {
    /// Why a workspace does not accept the current sign-in.
    public enum Block: Equatable, Sendable {
        /// It asks for a second factor.
        case twoFactor

        /// It asks for single sign-on.
        case singleSignOn

        /// It asks for another way to sign in.
        case signInMethod

        /// What the person can do about it.
        public var message: String {
            switch self {
            case .twoFactor:
                "This workspace needs two-factor authentication. Turn it on for your account, "
                    + "then sign out and sign in again."
            case .singleSignOn:
                "This workspace needs single sign-on. Sign out, then sign in with it."
            case .signInMethod:
                "This workspace does not accept the way you signed in. Sign out, then sign in "
                    + "another way."
            }
        }
    }

    /// The workspace's identifier.
    public let id: String

    /// The workspace's name.
    public let name: String

    /// The workspace's name in addresses.
    public let slug: String

    /// The names it had in addresses before, which old links still use.
    let retiredSlugs: [String]

    /// Why it does not accept the current sign-in, or `nil` when it does.
    public let block: Block?

    /// Whether it uses initiatives.
    public let hasInitiatives: Bool

    /// Whether it uses documents.
    public let hasDocuments: Bool

    /// Takes what the app needs from the API's workspace.
    ///
    /// - Parameter workspace: The API's workspace.
    init(_ workspace: Components.Schemas.WorkspaceRead) {
        id = workspace.id
        name = workspace.name
        slug = workspace.slug
        retiredSlugs = workspace.retiredSlugs ?? []
        hasInitiatives = workspace.features?.initiatives ?? true
        hasDocuments = workspace.features?.documents ?? true
        if workspace.authPolicyBlocked == true {
            switch workspace.authPolicyReason {
            case .twoFactor:
                block = .twoFactor
            case .sso:
                block = .singleSignOn
            case .signInMethod, nil:
                block = .signInMethod
            }
        } else {
            block = nil
        }
    }
}

extension [Workspace] {
    /// Finds the workspace a link means. A slug in use wins over the same slug given up earlier.
    ///
    /// - Parameter slug: The slug in the link.
    /// - Returns: The workspace, or `nil` when none answers to the slug.
    func answering(to slug: String) -> Workspace? {
        first { $0.slug == slug } ?? first { $0.retiredSlugs.contains(slug) }
    }
}
