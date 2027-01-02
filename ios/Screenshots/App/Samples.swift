import Foundation
import StanduplessAPI

/// The moment every sample was made.
private let sampleDate = Date(timeIntervalSince1970: 1_767_225_600)

extension Components.Schemas.UserRead {
    /// The person who is signed in.
    static let sample = Self(
        displayName: "Sam Sample",
        email: "sam@example.com",
        emailNotifications: true,
        emailVerified: true,
        id: "sample-user",
        notificationPreferences: .init()
    )
}

extension Components.Schemas.WorkspaceRead {
    /// The workspaces to switch between, one of them with a name too long for a narrow screen.
    static let samples = [
        sample("northwind", name: "Northwind"),
        sample("fabrikam", name: "Fabrikam Research and Development, Europe"),
        sample("contoso", name: "Contoso"),
    ]

    /// Makes a workspace.
    ///
    /// - Parameters:
    ///   - id: The identifier and slug.
    ///   - name: The name.
    /// - Returns: The workspace.
    private static func sample(_ id: String, name: String) -> Self {
        Self(createdAt: sampleDate, id: id, name: name, plan: "free", slug: id)
    }
}

extension [Components.Schemas.TeamRead] {
    /// Makes a workspace's teams: two with sub-teams, and one with a long name.
    ///
    /// - Parameter workspaceID: The workspace.
    /// - Returns: The teams.
    static func samples(in workspaceID: String) -> Self {
        [
            sample("ENG", name: "Engineering"),
            sample("WEB", name: "Web", parent: "ENG"),
            sample("MOB", name: "Mobile", parent: "ENG"),
            sample("DES", name: "Design"),
            sample("RES", name: "Research", parent: "DES"),
            sample("CUS", name: "Customer support and onboarding, worldwide"),
            sample("OPS", name: "Operations"),
        ]
        .map { team in
            var team = team
            team.workspaceId = workspaceID
            return team
        }
    }

    /// Makes a team.
    ///
    /// - Parameters:
    ///   - key: The identifier and key prefix.
    ///   - name: The name.
    ///   - parent: The team above it, if any.
    /// - Returns: The team.
    private static func sample(_ key: String, name: String, parent: String? = nil) -> Element {
        Element(
            createdAt: sampleDate,
            estimateScale: "none",
            id: key,
            isMember: true,
            keyPrefix: key,
            name: name,
            parentTeamId: parent,
            updatedAt: sampleDate,
            workspaceId: ""
        )
    }
}

extension [Components.Schemas.ProjectRead] {
    /// Makes a workspace's projects: one of each status, and one with a long name.
    ///
    /// - Parameter workspaceID: The workspace.
    /// - Returns: The projects.
    static func samples(in workspaceID: String) -> Self {
        let projects: [(name: String, status: Element.StatusPayload)] = [
            ("Spring launch", .inProgress),
            ("Move the billing history to the new ledger without downtime", .planned),
            ("Faster search", .backlog),
            ("Partner portal", .paused),
            ("Brand refresh", .completed),
            ("Fax support", .canceled),
        ]
        return projects.enumerated().map { index, project in
            Element(
                counts: .init(),
                createdAt: sampleDate,
                createdBy: "sample-user",
                name: project.name,
                projectId: "project-\(index)",
                status: project.status,
                teamId: "ENG",
                teamIds: ["ENG"],
                updatedAt: sampleDate,
                workspaceId: workspaceID
            )
        }
    }
}
