import Foundation

/// A passkey's answer to a ``PasskeyChallenge``, in the form the server reads.
public struct PasskeyAssertion: Equatable, Sendable {
    /// Which passkey answered.
    let credentialID: Secret

    /// What the system says was signed, and for which site.
    let clientData: Secret

    /// What the authenticator says about itself and the person.
    let authenticatorData: Secret

    /// The signature over both.
    let signature: Secret

    /// The account the passkey belongs to, when the authenticator names it.
    let userHandle: Secret?

    /// Encodes the parts of an answer.
    ///
    /// - Parameters:
    ///   - credentialID: Which passkey answered.
    ///   - clientData: The client data JSON, exactly as the system made it.
    ///   - authenticatorData: The authenticator data.
    ///   - signature: The signature.
    ///   - userHandle: The account the passkey belongs to. Empty means that it is not named.
    public init(
        credentialID: Data,
        clientData: Data,
        authenticatorData: Data,
        signature: Data,
        userHandle: Data
    ) {
        self.credentialID = Secret(credentialID.base64URL)
        self.clientData = Secret(clientData.base64URL)
        self.authenticatorData = Secret(authenticatorData.base64URL)
        self.signature = Secret(signature.base64URL)
        self.userHandle = userHandle.isEmpty ? nil : Secret(userHandle.base64URL)
    }
}
