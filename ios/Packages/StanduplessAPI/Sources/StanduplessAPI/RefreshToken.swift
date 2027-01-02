import Foundation

/// The token that keeps a session going, as the cookie the server sets and expects back.
///
/// The server only ever sends it in a cookie, and names the cookie after its environment, so the
/// name is kept with the value.
public struct RefreshToken: Equatable, Sendable {
    /// The cookie as the `Cookie` header carries it, which is also the form to store.
    public let cookie: Secret

    /// Reads back a stored token, or answers `nil` when it is not a refresh cookie.
    ///
    /// - Parameter cookie: The value of ``cookie`` when it was stored.
    public init?(cookie: String) {
        let parts = cookie.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
        guard parts.count == 2 else {
            return nil
        }
        self.init(name: String(parts[0]), value: String(parts[1]))
    }

    /// Takes the token out of a response, or answers `nil` when the response sets none.
    ///
    /// - Parameter response: The answer to a sign-in or a refresh.
    public init?(response: HTTPURLResponse) {
        guard
            let url = response.url,
            let header = response.value(forHTTPHeaderField: "Set-Cookie")
        else {
            return nil
        }
        let tokens = HTTPCookie.cookies(withResponseHeaderFields: ["Set-Cookie": header], for: url)
            .compactMap { Self(name: $0.name, value: $0.value) }
        guard let token = tokens.last else {
            return nil
        }
        self = token
    }

    /// Accepts only the refresh cookie, with a value that is safe to put in a header.
    ///
    /// - Parameters:
    ///   - name: The cookie's name.
    ///   - value: The cookie's value.
    private init?(name: String, value: String) {
        guard
            name.wholeMatch(of: /wp_refresh(_[a-z0-9_]+)?/) != nil,
            value.wholeMatch(of: /[A-Za-z0-9._~\-]+/) != nil
        else {
            return nil
        }
        cookie = Secret("\(name)=\(value)")
    }
}
