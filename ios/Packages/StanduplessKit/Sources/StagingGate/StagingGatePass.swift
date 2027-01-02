import Foundation
import StanduplessAPI

/// The cookies that the staging gate gives somebody who signed in to it.
struct StagingGatePass: Equatable, Sendable {
    /// The cookies the gate sets. It needs all of them.
    private static let names = [
        "CloudFront-Hash-Algorithm", "CloudFront-Key-Pair-Id", "CloudFront-Policy",
        "CloudFront-Signature",
    ]

    /// The cookies in the form of a `Cookie` header.
    let header: Secret

    /// When the first of them expires.
    let expires: Date

    /// Picks the gate's cookies out of a browser's, or answers `nil` when one is missing.
    ///
    /// - Parameters:
    ///   - cookies: The browser's cookies.
    ///   - host: The staging web app's host, which the cookies must belong to.
    ///   - now: The time. Cookies that expired do not count.
    init?(cookies: [HTTPCookie], host: String, now: Date) {
        var pairs: [String] = []
        var expires = Date.distantFuture
        for name in Self.names {
            let cookie = cookies.first {
                $0.name == name && $0.isSecure && [host, ".\(host)"].contains($0.domain)
            }
            guard
                let cookie,
                let end = cookie.expiresDate, end > now,
                cookie.value.wholeMatch(of: /[A-Za-z0-9_~\-]+/) != nil
            else {
                return nil
            }
            pairs.append("\(name)=\(cookie.value)")
            expires = min(expires, end)
        }
        header = Secret(pairs.joined(separator: "; "))
        self.expires = expires
    }
}
