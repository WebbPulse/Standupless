import Foundation

/// What the server wants a passkey to sign. It works once, for five minutes.
public struct PasskeyChallenge: Sendable {
    /// The bytes to sign.
    public let bytes: Data

    /// The site the passkey must belong to, which is always this build's own host.
    public let relyingParty: String

    /// Names the challenge when its answer is sent.
    let id: Secret

    /// Creates a challenge.
    ///
    /// - Parameters:
    ///   - id: Names the challenge when its answer is sent.
    ///   - bytes: The bytes to sign.
    ///   - relyingParty: The site the passkey must belong to.
    init(id: Secret, bytes: Data, relyingParty: String) {
        self.id = id
        self.bytes = bytes
        self.relyingParty = relyingParty
    }
}

extension PasskeyChallenge: CustomStringConvertible, CustomDebugStringConvertible {
    /// The site alone, without the challenge.
    public var description: String {
        "<passkey challenge for \(relyingParty)>"
    }

    /// The same text, which string interpolation of a container uses.
    public var debugDescription: String {
        description
    }
}

extension PasskeyChallenge: CustomReflectable {
    /// A mirror with no children, so that `dump` does not show the bytes either.
    public var customMirror: Mirror {
        Mirror(self, children: [:])
    }
}
