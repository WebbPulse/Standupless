import Foundation

/// Stops a redirect from carrying a signed request away from the API.
final class RedirectGuard: NSObject, URLSessionTaskDelegate {
    /// The only server a redirect may lead to.
    private let server: APIServer

    /// Creates the guard.
    ///
    /// - Parameter server: The only server a redirect may lead to.
    init(server: APIServer) {
        self.server = server
    }

    /// Follows a redirect only when it stays on the API's origin.
    ///
    /// - Parameters:
    ///   - session: The session that received the redirect.
    ///   - task: The task that received the redirect.
    ///   - response: The redirect response.
    ///   - request: The request that following it would send.
    /// - Returns: The request to send, or `nil` to answer the redirect response itself.
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest
    ) async -> URLRequest? {
        guard let url = request.url, server.hasSameOrigin(as: url) else {
            return nil
        }
        return request
    }
}
