import Foundation
import OpenAPIRuntime
import StanduplessAPI

import struct os.OSAllocatedUnfairLock

/// Gets the staging app's API calls through the gate in front of staging.
///
/// It holds the cookies of a person's own sign-in to the gate, and gives them to one host only.
/// Production builds do not contain it.
final class StagingGate: Sendable {
    /// The staging web app's host.
    let host: String

    /// The staging API, which is the only server that gets the cookies.
    private let server: APIServer

    /// Tells the time.
    private let now: @Sendable () -> Date

    /// The cookies, if somebody signed in to the gate.
    private let pass = OSAllocatedUnfairLock<StagingGatePass?>(initialState: nil)

    /// Creates the gate, closed.
    ///
    /// - Parameters:
    ///   - host: The staging web app's host.
    ///   - server: The staging API.
    ///   - now: Tells the time.
    init(host: String, server: APIServer, now: @escaping @Sendable () -> Date = { Date() }) {
        self.host = host
        self.server = server
        self.now = now
    }

    /// The page where somebody signs in to the gate.
    var signInPage: URL? {
        URL(string: "https://\(host)/_auth/login")
    }

    /// Takes the gate's cookies from a browser's. Without all of them, the gate is closed.
    ///
    /// - Parameter cookies: The browser's cookies.
    /// - Returns: When the cookies expire, or `nil` when the gate is closed.
    func open(with cookies: [HTTPCookie]) -> Date? {
        let pass = StagingGatePass(cookies: cookies, host: host, now: now())
        self.pass.withLock { $0 = pass }
        return pass?.expires
    }

    /// Adds the cookies to a request's own, and drops them once they expired.
    ///
    /// - Parameters:
    ///   - cookie: The request's own `Cookie` header, if it has one.
    ///   - url: Where the request goes.
    /// - Returns: The header to send. It is unchanged for any server but the staging API.
    func cookies(addedTo cookie: String?, for url: URL?) -> String? {
        guard
            let url, url.scheme?.lowercased() == "https", (url.port ?? 443) == 443,
            url.host()?.lowercased() == server.baseURL.host()?.lowercased()
        else {
            return cookie
        }
        let now = self.now()
        let pass = self.pass.withLock { pass in
            if let expires = pass?.expires, expires <= now {
                pass = nil
            }
            return pass
        }
        guard let pass else {
            return cookie
        }
        return [cookie, pass.header.value].compactMap(\.self).joined(separator: "; ")
    }

    /// Makes a sender that adds the cookies.
    ///
    /// - Parameter send: What sends the requests.
    /// - Returns: The sender.
    func sending(through send: @escaping SessionAPI.Send) -> SessionAPI.Send {
        { request in
            var request = request
            request.setValue(
                self.cookies(
                    addedTo: request.value(forHTTPHeaderField: "Cookie"),
                    for: request.url
                ),
                forHTTPHeaderField: "Cookie"
            )
            return try await send(request)
        }
    }

    /// Makes a transport that adds the cookies.
    ///
    /// - Parameter transport: What sends the requests.
    /// - Returns: The transport.
    func sending(through transport: any ClientTransport) -> any ClientTransport {
        StagingGateTransport(gate: self, transport: transport)
    }
}
