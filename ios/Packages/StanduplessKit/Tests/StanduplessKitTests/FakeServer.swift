import Foundation
import HTTPTypes
import OpenAPIRuntime
import StanduplessAPI
import Testing

/// Follows the server's rules for refresh tokens, and answers API calls by their access token.
///
/// A used refresh token is answered again until ``forgetUsedTokens()``, which stands for the ten
/// seconds passing. After that, using it again revokes the session.
actor FakeServer: ClientTransport {
    /// What happens to a refresh on its way.
    enum Mishap {
        /// The request never reaches the server.
        case requestLost

        /// The server uses the token, and its answer is lost.
        case answerLost

        /// The server answers with a status and no reason.
        case status(Int)
    }

    /// The requests so far, as `refresh`, `logout` or an access token and a path.
    private(set) var log: [String] = []

    /// The most refreshes that were being answered at the same time.
    private(set) var mostRefreshesAtOnce = 0

    /// What happens to the next refreshes, in order.
    private var mishaps: [Mishap] = []

    /// Each session's account by refresh token.
    private var accounts: [String: String]

    /// The refresh tokens that were used.
    private var used: Set<String> = []

    /// Whether used tokens are still answered again.
    private var repeatsAnswers = true

    /// The accounts whose session was revoked.
    private(set) var revoked: Set<String> = []

    /// The access tokens that are accepted.
    private var accepted: Set<String> = []

    /// Numbers the tokens.
    private var counter = 0

    /// How many refreshes are being answered now.
    private var refreshesNow = 0

    /// Holds API calls or refreshes back until it is opened.
    private var gate: Gate?

    /// Creates the server.
    ///
    /// - Parameter accounts: Each session's account by its refresh token.
    init(accounts: [String: String] = ["r0": "a"]) {
        self.accounts = accounts
    }

    /// Plans what happens to the next refreshes.
    ///
    /// - Parameter mishaps: What happens, in order.
    func plan(_ mishaps: Mishap...) {
        self.mishaps = mishaps
    }

    /// Stops repeating answers to used tokens.
    func forgetUsedTokens() {
        repeatsAnswers = false
    }

    /// Accepts an access token that came with a sign-in.
    ///
    /// - Parameter token: The token.
    func accept(_ token: String) {
        accepted.insert(token)
    }

    /// Holds back every answer from now on.
    ///
    /// - Parameter gate: What to wait for.
    func hold(at gate: Gate) {
        self.gate = gate
    }

    /// Answers a request to the sign-in service.
    ///
    /// - Parameter request: The request.
    /// - Returns: The body and the response.
    /// - Throws: A `URLError` when the answer is lost.
    func answer(_ request: URLRequest) async throws -> (Data, URLResponse) {
        let cookie = request.value(forHTTPHeaderField: "Cookie") ?? ""
        let token = String(cookie.dropFirst("wp_refresh=".count))
        if request.url?.path() == "/api/auth/logout" {
            log.append("logout \(token)")
            accounts[token].map { _ = revoked.insert($0) }
            return try respond(to: request, 200, "{}")
        }
        log.append("refresh \(token)")
        refreshesNow += 1
        mostRefreshesAtOnce = max(mostRefreshesAtOnce, refreshesNow)
        defer { refreshesNow -= 1 }
        await gate?.pass()
        await Task.yield()
        return try refresh(token, request)
    }

    /// Answers a refresh.
    ///
    /// - Parameters:
    ///   - token: The refresh token.
    ///   - request: The request.
    /// - Returns: The body and the response.
    /// - Throws: A `URLError` when the answer is lost.
    private func refresh(_ token: String, _ request: URLRequest) throws -> (Data, URLResponse) {
        let mishap = mishaps.isEmpty ? nil : mishaps.removeFirst()
        switch mishap {
        case .requestLost:
            throw URLError(.notConnectedToInternet)
        case .status(let status):
            return try respond(to: request, status, "{}")
        case .answerLost, nil:
            break
        }
        guard let account = accounts[token], !revoked.contains(account) else {
            return try respond(to: request, 401, #"{"error_code":"NO_SESSION"}"#)
        }
        if used.contains(token), !repeatsAnswers {
            revoked.insert(account)
            return try respond(to: request, 401, #"{"error_code":"NO_SESSION"}"#)
        }
        used.insert(token)
        counter += 1
        accounts["r\(counter)"] = account
        accepted.insert("\(account)\(counter)")
        if case .answerLost = mishap {
            throw URLError(.networkConnectionLost)
        }
        return try respond(
            to: request,
            200,
            #"{"access_token":"\#(account)\#(counter)"}"#,
            cookie: "wp_refresh=r\(counter)"
        )
    }

    /// Answers an API call: 200 with an accepted token, or else 401.
    func send(
        _ request: HTTPRequest,
        body: HTTPBody?,
        baseURL: URL,
        operationID: String
    ) async throws -> (HTTPResponse, HTTPBody?) {
        let token = request.headerFields[.authorization].map { String($0.dropFirst(7)) }
        log.append("\(token ?? "unsigned") \(request.path ?? "")")
        await gate?.pass()
        let isAccepted = token.map(accepted.contains) ?? false
        return (
            HTTPResponse(
                status: isAccepted ? .ok : .unauthorized,
                headerFields: [.contentType: "application/json"]
            ),
            HTTPBody(isAccepted ? #"{"workspaces":[]}"# : "{}")
        )
    }

    /// Makes a response.
    ///
    /// - Parameters:
    ///   - request: The request to answer.
    ///   - status: The status code.
    ///   - body: The body.
    ///   - cookie: The cookie to set, if any.
    /// - Returns: The body and the response.
    /// - Throws: An error when the response cannot be made.
    private func respond(
        to request: URLRequest,
        _ status: Int,
        _ body: String,
        cookie: String? = nil
    ) throws -> (Data, URLResponse) {
        let response = HTTPURLResponse(
            url: try #require(request.url),
            statusCode: status,
            httpVersion: nil,
            headerFields: cookie.map { ["Set-Cookie": $0] }
        )
        return (Data(body.utf8), try #require(response))
    }
}

/// Holds callers back until it is opened, and tells when one has arrived.
actor Gate {
    /// Whether callers may pass.
    private var isOpen = false

    /// How many callers have arrived.
    private(set) var arrivals = 0

    /// The callers that are waiting.
    private var waiting: [CheckedContinuation<Void, Never>] = []

    /// Waits until the gate is open.
    func pass() async {
        arrivals += 1
        if !isOpen {
            await withCheckedContinuation { waiting.append($0) }
        }
    }

    /// Waits until a caller has arrived.
    func arrival() async {
        while arrivals == 0 {
            await Task.yield()
        }
    }

    /// Lets everyone through from now on.
    func open() {
        isOpen = true
        waiting.forEach { $0.resume() }
        waiting = []
    }
}
