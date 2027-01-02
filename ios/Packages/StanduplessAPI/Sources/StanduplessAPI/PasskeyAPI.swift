import Foundation

/// The tokens that a finished sign-in answers with.
public struct SignInTokens: Equatable, Sendable {
    /// The first access token.
    public let accessToken: Secret

    /// The token that keeps the session going.
    public let refreshToken: RefreshToken

    /// Pairs the tokens of one sign-in.
    ///
    /// - Parameters:
    ///   - accessToken: The first access token.
    ///   - refreshToken: The token that keeps the session going.
    public init(accessToken: Secret, refreshToken: RefreshToken) {
        self.accessToken = accessToken
        self.refreshToken = refreshToken
    }
}

/// Why a passkey sign-in did not finish. It never carries any part of the exchange.
public enum PasskeyError: Error, Equatable {
    /// No answer arrived.
    case noAnswer(URLError.Code)

    /// The server turned the request away or failed.
    case refused(status: Int)

    /// The server answered with something that cannot be used.
    case unusableAnswer

    /// The server asked for a passkey of a site that is not this build's own.
    case wrongSite

    /// The server wants a second proof, which the app cannot give.
    case secondFactorNeeded
}

/// Calls the sign-in service's passkey routes.
///
/// Those routes are not in the API schema, so the generated client does not have them.
public struct PasskeyAPI: Sendable {
    /// The fewest bytes a challenge may have, as the WebAuthn standard asks.
    private static let shortestChallenge = 16

    /// The web app's host, which passkeys belong to.
    public let host: String

    /// The server to call.
    private let server: APIServer

    /// Sends the requests.
    private let send: SessionAPI.Send

    /// Creates the caller.
    ///
    /// - Parameters:
    ///   - server: The server to call.
    ///   - send: What sends the requests. Leave it out to use the network.
    public init(server: APIServer, send: SessionAPI.Send? = nil) {
        self.server = server
        host = String((server.baseURL.host() ?? "").trimmingPrefix("api."))
        if let send {
            self.send = send
        } else {
            let session = URLSession.standupless(server: server)
            self.send = { try await session.data(for: $0) }
        }
    }

    /// Asks for a challenge that any passkey of this site can answer.
    ///
    /// - Returns: The challenge, which is always for this build's own host.
    /// - Throws: ``PasskeyError`` when there is no usable one.
    public func challenge() async throws(PasskeyError) -> PasskeyChallenge {
        let (data, _) = try await post("/api/auth/login/passkey/options", body: Data("{}".utf8))
        guard
            let options = try? JSONDecoder().decode(Options.self, from: data),
            !options.challengeID.isEmpty,
            let bytes = Data(base64URL: options.publicKey.challenge),
            bytes.count >= Self.shortestChallenge
        else {
            throw .unusableAnswer
        }
        guard options.publicKey.rpId == host else {
            throw .wrongSite
        }
        return PasskeyChallenge(
            id: Secret(options.challengeID),
            bytes: bytes,
            relyingParty: host
        )
    }

    /// Trades a passkey's answer for the tokens of a new session.
    ///
    /// - Parameters:
    ///   - assertion: The passkey's answer.
    ///   - challenge: The challenge it answers.
    /// - Returns: The tokens.
    /// - Throws: ``PasskeyError`` when nobody was signed in.
    public func signIn(
        with assertion: PasskeyAssertion,
        for challenge: PasskeyChallenge
    ) async throws(PasskeyError) -> SignInTokens {
        guard
            let body = try? JSONEncoder().encode(Answer(challenge: challenge, assertion: assertion))
        else {
            throw .unusableAnswer
        }
        let (data, response) = try await post("/api/auth/login/passkey/verify", body: body)
        let result = try? JSONDecoder().decode(Result.self, from: data)
        if result?.needsSecondFactor == true {
            throw .secondFactorNeeded
        }
        guard
            let accessToken = result?.accessToken, !accessToken.isEmpty,
            let refreshToken = RefreshToken(response: response)
        else {
            throw .unusableAnswer
        }
        return SignInTokens(accessToken: Secret(accessToken), refreshToken: refreshToken)
    }

    /// Sends a JSON body and accepts only a 200.
    ///
    /// - Parameters:
    ///   - path: The path to call.
    ///   - body: The JSON to send.
    /// - Returns: The answer's body and the answer.
    /// - Throws: ``PasskeyError`` for anything but a 200.
    private func post(
        _ path: String,
        body: Data
    ) async throws(PasskeyError) -> (Data, HTTPURLResponse) {
        var request = URLRequest(
            url: server.baseURL.appending(path: path),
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
        guard response.statusCode == 200 else {
            throw .refused(status: response.statusCode)
        }
        return (data, response)
    }
}

extension PasskeyAPI {
    /// The parts of the options that are read.
    private struct Options: Decodable {
        /// Names the challenge.
        let challengeID: String

        /// What the passkey is asked for.
        let publicKey: PublicKey

        /// The names the server uses.
        enum CodingKeys: String, CodingKey {
            /// The challenge name's key.
            case challengeID = "challenge_id"

            /// The request's key.
            case publicKey
        }
    }

    /// What the passkey is asked for.
    private struct PublicKey: Decodable {
        /// The bytes to sign, in base64url.
        let challenge: String

        /// The site the passkey must belong to.
        let rpId: String
    }

    /// The parts of a sign-in's result that are read.
    private struct Result: Decodable {
        /// The access token, when somebody was signed in.
        let accessToken: String?

        /// Whether the server wants a second proof instead.
        let needsSecondFactor: Bool?

        /// The names the server uses.
        enum CodingKeys: String, CodingKey {
            /// The access token's key.
            case accessToken = "access_token"

            /// The second proof's key.
            case needsSecondFactor = "mfa_required"
        }
    }

    /// The body that answers a challenge.
    private struct Answer: Encodable {
        /// Names the challenge.
        let challengeID: String

        /// The passkey's answer.
        let credential: Credential

        /// The names the server uses.
        enum CodingKeys: String, CodingKey {
            /// The challenge name's key.
            case challengeID = "challenge_id"

            /// The answer's key.
            case credential
        }

        /// Puts an answer in the server's form.
        ///
        /// - Parameters:
        ///   - challenge: The challenge.
        ///   - assertion: The passkey's answer to it.
        init(challenge: PasskeyChallenge, assertion: PasskeyAssertion) {
            challengeID = challenge.id.value
            credential = Credential(
                id: assertion.credentialID.value,
                rawId: assertion.credentialID.value,
                type: "public-key",
                response: Response(
                    clientDataJSON: assertion.clientData.value,
                    authenticatorData: assertion.authenticatorData.value,
                    signature: assertion.signature.value,
                    userHandle: assertion.userHandle?.value
                )
            )
        }
    }

    /// A passkey's answer, under the names of the WebAuthn standard.
    private struct Credential: Encodable {
        /// Which passkey answered.
        let id: String

        /// The same identifier, which the standard asks for twice.
        let rawId: String

        /// The kind of credential.
        let type: String

        /// The signed parts.
        let response: Response
    }

    /// The signed parts of a passkey's answer, under the names of the WebAuthn standard.
    private struct Response: Encodable {
        /// What the system says was signed.
        let clientDataJSON: String

        /// What the authenticator says.
        let authenticatorData: String

        /// The signature.
        let signature: String

        /// The account, which is left out when the authenticator does not name it.
        let userHandle: String?
    }
}
