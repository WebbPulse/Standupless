import Foundation

/// Why a browser sign-in could not be redeemed. It never carries any part of the exchange.
public enum BrowserSignInError: Error, Equatable {
    /// No answer arrived.
    case noAnswer(URLError.Code)

    /// The code is expired, already used or not for this app. Only a new sign-in helps.
    case codeNotAccepted

    /// The server turned the request away or failed.
    case refused(status: Int)

    /// The server answered with something that cannot be used.
    case unusableAnswer
}

/// Knows the web app's handoff page, which signs somebody in and gives the app a code.
///
/// Its routes are not in the API schema, so the generated client does not have them.
public struct BrowserSignInAPI: Sendable {
    /// The custom URL scheme that returns to this build.
    public let scheme: String

    /// The web app's host.
    private let host: String

    /// The server to call.
    private let server: APIServer

    /// Sends the requests.
    private let send: SessionAPI.Send

    /// Creates the caller.
    ///
    /// - Parameters:
    ///   - host: The web app's host.
    ///   - scheme: The custom URL scheme that returns to this build.
    ///   - server: The server to call.
    ///   - send: What sends the requests. Leave it out to use the network.
    public init(
        host: String,
        scheme: String,
        server: APIServer,
        send: SessionAPI.Send? = nil
    ) {
        self.host = host
        self.scheme = scheme
        self.server = server
        if let send {
            self.send = send
        } else {
            let session = URLSession.standupless(server: server)
            self.send = { try await session.data(for: $0) }
        }
    }

    /// Makes the address of the page to open.
    ///
    /// - Parameter challenge: The challenge of this sign-in's ``ProofKey``.
    /// - Returns: The address, or `nil` when the host cannot be part of one.
    public func page(challenge: String) -> URL? {
        var components = URLComponents()
        components.scheme = "https"
        components.host = host
        components.path = "/desktop-handoff"
        components.queryItems = [
            URLQueryItem(name: "code_challenge", value: challenge),
            URLQueryItem(name: "scheme", value: scheme),
            URLQueryItem(name: "in-app", value: "1"),
        ]
        return components.url
    }

    /// Reads the code from a callback, if it is exactly what the page sends.
    ///
    /// - Parameter callback: The address the browser came back with.
    /// - Returns: The code, or `nil` when anything about the address differs.
    public func code(in callback: URL) -> Secret? {
        let text = callback.absoluteString
        let start = "\(scheme)://auth/handoff?code="
        guard
            text.hasPrefix(start),
            let code = text.dropFirst(start.count).wholeMatch(of: /[A-Za-z0-9_\-]{1,128}/)
        else {
            return nil
        }
        return Secret(String(code.output))
    }

    /// Trades a code for the tokens of a new session.
    ///
    /// The server takes each code once, so a code is never worth a second try.
    ///
    /// - Parameters:
    ///   - code: The code from the callback.
    ///   - verifier: The verifier of the ``ProofKey`` that the page was opened with.
    /// - Returns: The tokens.
    /// - Throws: ``BrowserSignInError`` when nobody was signed in.
    public func redeem(
        _ code: Secret,
        verifier: Secret
    ) async throws(BrowserSignInError) -> SignInTokens {
        let exchange = Exchange(code: code.value, codeVerifier: verifier.value, scheme: scheme)
        guard let body = try? JSONEncoder().encode(exchange) else {
            throw .unusableAnswer
        }
        let (data, response) = try await post(body)
        guard
            let result = try? JSONDecoder().decode(Result.self, from: data),
            !result.accessToken.isEmpty,
            let refreshToken = RefreshToken(response: response)
        else {
            throw .unusableAnswer
        }
        return SignInTokens(accessToken: Secret(result.accessToken), refreshToken: refreshToken)
    }

    /// Sends the exchange and accepts only a 200.
    ///
    /// - Parameter body: The JSON to send.
    /// - Returns: The answer's body and the answer.
    /// - Throws: ``BrowserSignInError`` for anything but a 200.
    private func post(_ body: Data) async throws(BrowserSignInError) -> (Data, HTTPURLResponse) {
        var request = URLRequest(
            url: server.baseURL.appending(path: "/api/auth/desktop-handoff/exchange"),
            timeoutInterval: 30
        )
        request.httpMethod = "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await send(request)
        } catch {
            throw .noAnswer((error as? URLError)?.code ?? .unknown)
        }
        guard let response = response as? HTTPURLResponse else {
            throw .unusableAnswer
        }
        switch response.statusCode {
        case 200:
            return (data, response)
        case 400:
            throw .codeNotAccepted
        default:
            throw .refused(status: response.statusCode)
        }
    }
}

extension BrowserSignInAPI {
    /// The body that redeems a code.
    private struct Exchange: Encodable {
        /// The code.
        let code: String

        /// The secret behind the challenge.
        let codeVerifier: String

        /// The scheme the code was made for.
        let scheme: String

        /// The names the server uses.
        enum CodingKeys: String, CodingKey {
            /// The code's key.
            case code

            /// The verifier's key.
            case codeVerifier = "code_verifier"

            /// The scheme's key.
            case scheme
        }
    }

    /// The part of the answer that is read.
    private struct Result: Decodable {
        /// The access token.
        let accessToken: String

        /// The names the server uses.
        enum CodingKeys: String, CodingKey {
            /// The access token's key.
            case accessToken = "access_token"
        }
    }
}
