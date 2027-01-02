import Foundation

/// A page the app leaves to the web.
///
/// The app may not sell anything or link to where that happens, so there is no page here for
/// billing or plans, and none may be added.
public enum WebPage: Hashable, Identifiable, Sendable {
    /// The workspace's initiatives.
    case initiatives

    /// The workspace's roadmap.
    case roadmap

    /// The workspace's settings.
    case settings

    /// One project, by its identifier.
    case project(id: String)

    /// A team's cycles, by the team's key prefix.
    case cycles(team: String)

    /// A team's documents, by the team's key prefix.
    case documents(team: String)

    /// The page itself, since no two are alike.
    public var id: Self {
        self
    }

    /// The page's path inside its workspace.
    private var segments: [String] {
        switch self {
        case .initiatives:
            ["initiatives"]
        case .roadmap:
            ["roadmap"]
        case .settings:
            ["settings"]
        case .project(let id):
            ["projects", id]
        case .cycles(let team):
            ["team", team, "cycles"]
        case .documents(let team):
            ["team", team, "documents"]
        }
    }

    /// Makes the page's address, with the mark that makes the web hide prices and purchases for
    /// as long as the page is open.
    ///
    /// - Parameters:
    ///   - host: The host the web app is served from.
    ///   - workspace: The workspace's slug.
    /// - Returns: The address, or `nil` when the host is not valid.
    public func url(host: String, workspace: String) -> URL? {
        let allowed = CharacterSet(charactersIn: "-_").union(.alphanumerics)
        let path = (["w", workspace] + segments).compactMap {
            $0.addingPercentEncoding(withAllowedCharacters: allowed)
        }
        return URL(string: "https://\(host)/\(path.joined(separator: "/"))?in-app=1")
    }
}
