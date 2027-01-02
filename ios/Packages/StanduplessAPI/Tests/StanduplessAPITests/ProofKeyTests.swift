import Foundation
import Testing

@testable import StanduplessAPI

/// Covers the secret behind a browser sign-in.
@Suite("Proof key")
struct ProofKeyTests {
    /// The example of RFC 7636, appendix B.
    @Test("Makes the challenge of the standard's own example")
    func matchesStandard() throws {
        let verifier = Secret("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")

        let key = try #require(ProofKey(verifier: verifier))

        #expect(key.verifier == verifier)
        #expect(key.challenge == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
    }

    /// A verifier that could be guessed or repeated would prove nothing.
    @Test("Makes a new 256-bit verifier each time")
    func isRandom() {
        let keys = (0..<100).map { _ in ProofKey() }

        #expect(Set(keys.map(\.verifier.value)).count == 100)
        #expect(Set(keys.map(\.challenge)).count == 100)
        for key in keys {
            #expect(Data(base64URL: key.verifier.value)?.count == 32)
            #expect(ProofKey(verifier: key.verifier) == key)
        }
    }

    /// The server refuses these, so they are not worth sending.
    @Test(
        "Refuses a verifier the standard does not allow",
        arguments: [
            "", String(repeating: "a", count: 42), String(repeating: "a", count: 129),
            String(repeating: "a", count: 43) + "=", String(repeating: "a", count: 43) + "\n",
            String(repeating: "é", count: 43),
        ]
    )
    func refusesOthers(verifier: String) {
        #expect(ProofKey(verifier: Secret(verifier)) == nil)
    }

    /// Descriptions end up in logs and crash reports.
    @Test("Does not describe the verifier")
    func hidesVerifier() {
        let key = ProofKey()
        var text = "\(key) \([key])"
        dump(key, to: &text)

        #expect(!text.contains(key.verifier.value))
    }
}
