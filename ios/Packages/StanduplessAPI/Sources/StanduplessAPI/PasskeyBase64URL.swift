import Foundation

extension Data {
    /// Base64url without padding, which is how passkey data is written in JSON.
    var base64URL: String {
        base64EncodedString()
            .replacing("+", with: "-")
            .replacing("/", with: "_")
            .replacing("=", with: "")
    }

    /// Reads base64url without padding, or answers `nil` when the text is anything else.
    ///
    /// - Parameter text: The text to read.
    init?(base64URL text: String) {
        guard text.wholeMatch(of: /[A-Za-z0-9_\-]*/) != nil else {
            return nil
        }
        let padding = String(repeating: "=", count: (4 - text.count % 4) % 4)
        self.init(
            base64Encoded: text.replacing("-", with: "+").replacing("_", with: "/") + padding
        )
    }
}
