import CryptoKit
import Foundation

/// The secret that proves a browser sign-in came back to the app that started it.
///
/// This is the S256 method of RFC 7636. The browser only ever sees the challenge.
public struct ProofKey: Equatable, Sendable {
    /// The secret, which is sent once, to redeem the code.
    public let verifier: Secret

    /// The verifier's SHA-256 in base64url, which the browser is given.
    public let challenge: String

    /// Makes a key from 256 random bits of the system's secure generator.
    public init() {
        let bytes = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
        self.init(unchecked: bytes.base64URL)
    }

    /// Makes the key of a verifier, or answers `nil` when RFC 7636 does not allow it.
    ///
    /// - Parameter verifier: The verifier.
    public init?(verifier: Secret) {
        guard verifier.value.wholeMatch(of: /[A-Za-z0-9._~\-]{43,128}/) != nil else {
            return nil
        }
        self.init(unchecked: verifier.value)
    }

    /// Makes the key of a verifier that is known to be allowed.
    ///
    /// - Parameter verifier: The verifier.
    private init(unchecked verifier: String) {
        self.verifier = Secret(verifier)
        challenge = Data(SHA256.hash(data: Data(verifier.utf8))).base64URL
    }
}
