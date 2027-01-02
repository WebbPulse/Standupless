import Foundation
import os

/// Answers the first path with a redirect and the redirected path with an empty list.
final class RedirectingProtocol: URLProtocol {
    /// The redirect target and the number of requests seen.
    private static let state = OSAllocatedUnfairLock(initialState: (location: "", count: 0))

    /// How many requests were made since the last reset.
    static var requestCount: Int {
        state.withLock { $0.count }
    }

    /// Starts over with a new redirect target.
    ///
    /// - Parameter location: Where the first request is sent on to.
    static func reset(location: String) {
        state.withLock { $0 = (location, 0) }
    }

    /// Handles every request, so that nothing reaches the network.
    override static func canInit(with request: URLRequest) -> Bool {
        true
    }

    /// Uses the request as it is.
    override static func canonicalRequest(for request: URLRequest) -> URLRequest {
        request
    }

    /// Answers the request.
    override func startLoading() {
        let location = Self.state.withLock { state in
            state.count += 1
            return state.location
        }
        guard let url = request.url else {
            return
        }
        if url.path() == "/moved" {
            respond(to: url, status: 200, headers: ["Content-Type": "application/json"])
            client?.urlProtocol(self, didLoad: Data(#"{"workspaces":[]}"#.utf8))
        } else if let target = URL(string: location) {
            redirect(from: url, to: target)
        }
        client?.urlProtocolDidFinishLoading(self)
    }

    /// Does nothing, because every answer is complete at once.
    override func stopLoading() {}

    /// Offers a redirect, then completes the redirect response in case it is refused.
    ///
    /// - Parameters:
    ///   - url: The URL that was requested.
    ///   - target: Where the redirect leads.
    private func redirect(from url: URL, to target: URL) {
        let response = HTTPURLResponse(
            url: url,
            statusCode: 302,
            httpVersion: nil,
            headerFields: ["Location": target.absoluteString]
        )
        guard let response else {
            return
        }
        var next = request
        next.url = target
        client?.urlProtocol(self, wasRedirectedTo: next, redirectResponse: response)
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    }

    /// Sends the response headers.
    ///
    /// - Parameters:
    ///   - url: The URL that was requested.
    ///   - status: The status code.
    ///   - headers: The response headers.
    private func respond(to url: URL, status: Int, headers: [String: String]) {
        guard
            let response = HTTPURLResponse(
                url: url,
                statusCode: status,
                httpVersion: nil,
                headerFields: headers
            )
        else {
            return
        }
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    }
}
