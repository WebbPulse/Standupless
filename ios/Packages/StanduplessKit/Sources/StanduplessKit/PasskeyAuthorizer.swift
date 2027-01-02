import AuthenticationServices
import StanduplessAPI
import SwiftUI

/// Asks the person for a passkey.
@MainActor
public protocol PasskeyAuthorizer {
    /// Has a passkey answer a challenge, after checking that its owner is there.
    ///
    /// - Parameter challenge: The challenge to answer.
    /// - Returns: The answer, or `nil` when the person closed the request.
    /// - Throws: An error when no passkey could answer.
    func answer(_ challenge: PasskeyChallenge) async throws -> PasskeyAssertion?
}

/// Asks with the system's own passkey sheet.
public struct SystemPasskeyAuthorizer: PasskeyAuthorizer {
    /// Shows the sheet over the screen it came from.
    private let controller: AuthorizationController

    /// Creates the authorizer.
    ///
    /// - Parameter controller: The `authorizationController` of the screen's environment.
    public init(controller: AuthorizationController) {
        self.controller = controller
    }

    /// Builds the system's request for a challenge.
    ///
    /// - Parameter challenge: The challenge to answer.
    /// - Returns: A request that insists on Face ID, Touch ID or the passcode.
    static func request(
        for challenge: PasskeyChallenge
    ) -> ASAuthorizationPlatformPublicKeyCredentialAssertionRequest {
        let provider = ASAuthorizationPlatformPublicKeyCredentialProvider(
            relyingPartyIdentifier: challenge.relyingParty
        )
        let request = provider.createCredentialAssertionRequest(challenge: challenge.bytes)
        request.userVerificationPreference = .required
        return request
    }

    /// Shows the sheet and waits for the person.
    public func answer(_ challenge: PasskeyChallenge) async throws -> PasskeyAssertion? {
        let result: ASAuthorizationResult
        do {
            result = try await controller.performRequest(Self.request(for: challenge))
        } catch let error as ASAuthorizationError where error.code == .canceled {
            return nil
        }
        guard
            case .passkeyAssertion(let credential) = result,
            let authenticatorData = credential.rawAuthenticatorData,
            let signature = credential.signature
        else {
            throw PasskeyError.unusableAnswer
        }
        return PasskeyAssertion(
            credentialID: credential.credentialID,
            clientData: credential.rawClientDataJSON,
            authenticatorData: authenticatorData,
            signature: signature,
            userHandle: credential.userID ?? Data()
        )
    }
}
