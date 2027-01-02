import StanduplessAPI

/// A team in the sidebar.
public struct Team: Equatable, Identifiable, Sendable {
    /// The team's identifier.
    public let id: String

    /// The team's name.
    public let name: String

    /// What the team's issue keys start with.
    public let keyPrefix: String

    /// Whether the team is listed under the team above it.
    public let isSubTeam: Bool

    /// Picks and orders the teams the sidebar lists, by the same rules as on the web.
    ///
    /// Retired teams are left out, and so are private teams the person is not in. Sub-teams come
    /// right after their parent, and the order is otherwise the server's.
    ///
    /// - Parameter teams: The API's teams.
    /// - Returns: The teams to list.
    static func sidebar(_ teams: [Components.Schemas.TeamRead]) -> [Self] {
        let listed = teams.filter {
            $0.retiredAt == nil && ($0._private != true || $0.isMember == true)
        }
        let topIDs = Set(listed.filter { $0.parentTeamId == nil }.map(\.id))
        let children = Dictionary(grouping: listed) { team in
            team.parentTeamId.flatMap { topIDs.contains($0) ? $0 : nil }
        }
        return (children[nil] ?? []).flatMap { team in
            [Self(team, isSubTeam: false)]
                + (children[team.id] ?? []).map { Self($0, isSubTeam: true) }
        }
    }

    /// Takes what the sidebar needs from the API's team.
    ///
    /// - Parameters:
    ///   - team: The API's team.
    ///   - isSubTeam: Whether the team is listed under the team above it.
    private init(_ team: Components.Schemas.TeamRead, isSubTeam: Bool) {
        id = team.id
        name = team.name
        keyPrefix = team.keyPrefix
        self.isSubTeam = isSubTeam
    }
}
