import Foundation

/// A place in the app that a link or a tapped notification leads to.
public enum Route: Equatable, Sendable {
    /// One issue, by its key such as `STUP-809`.
    case issue(workspace: String, key: String)

    /// The inbox, at one notification if the link names one.
    case inbox(workspace: String, notification: String?)

    /// The slug of the workspace the place is in.
    public var workspace: String {
        switch self {
        case .issue(let workspace, _), .inbox(let workspace, _):
            workspace
        }
    }

    /// Reads a universal link, or answers `nil` when it is not a place in this app.
    ///
    /// - Parameters:
    ///   - url: The link.
    ///   - host: The only host whose links count, which is the one this build is made for.
    public init?(url: URL, host: String) {
        guard
            let parts = URLComponents(url: url, resolvingAgainstBaseURL: true),
            parts.scheme?.lowercased() == "https",
            parts.host?.lowercased() == host.lowercased(),
            parts.port == nil || parts.port == 443,
            parts.user == nil,
            parts.password == nil
        else {
            return nil
        }
        self.init(parts: parts)
    }

    /// Reads the path in a notification's payload, or answers `nil` when it is not a place in
    /// this app.
    ///
    /// - Parameter pushPath: The path, such as `/w/webbpulse/issues/STUP-809`.
    public init?(pushPath: String) {
        guard
            let parts = URLComponents(string: pushPath, encodingInvalidCharacters: false),
            parts.scheme == nil,
            parts.host == nil
        else {
            return nil
        }
        self.init(parts: parts)
    }

    /// Reads the path and query that links and notifications share.
    ///
    /// The path is split before it is decoded, so an encoded slash cannot add a segment, and each
    /// segment is decoded once. One slash at the end is ignored, because the site's universal links
    /// match such an address too.
    ///
    /// - Parameter parts: The address, whose origin has been checked.
    private init?(parts: URLComponents) {
        var encoded = parts.percentEncodedPath.split(
            separator: "/",
            omittingEmptySubsequences: false
        )
        if encoded.count > 4, encoded.last?.isEmpty == true {
            encoded.removeLast()
        }
        let segments = encoded.compactMap { String($0).removingPercentEncoding }
        guard
            segments.count == encoded.count,
            segments.count >= 4,
            segments[0].isEmpty,
            segments[1] == "w",
            segments[2].wholeMatch(of: /[a-z0-9-]{3,40}/) != nil
        else {
            return nil
        }
        switch (segments[3], segments.count) {
        case ("issues", 5):
            guard segments[4].wholeMatch(of: /[A-Za-z][A-Za-z0-9]{1,5}-[0-9]{1,9}/) != nil else {
                return nil
            }
            self = .issue(workspace: segments[2], key: segments[4].uppercased())
        case ("inbox", 4):
            let names = (parts.queryItems ?? []).filter { $0.name == "n" }.map { $0.value ?? "" }
            guard
                names.count <= 1,
                names.allSatisfy({ $0.wholeMatch(of: /[A-Za-z0-9_-]{1,64}/) != nil })
            else {
                return nil
            }
            self = .inbox(workspace: segments[2], notification: names.first)
        default:
            return nil
        }
    }
}
