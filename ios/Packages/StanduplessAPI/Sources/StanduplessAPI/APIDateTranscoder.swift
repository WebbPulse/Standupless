import Foundation
import OpenAPIRuntime

/// Reads and writes the API's timestamps, which may or may not have fractions of a second.
///
/// The transcoder that comes with the runtime accepts only one of the two forms.
struct APIDateTranscoder: DateTranscoder {
    /// The form with fractions of a second.
    private static let fractional = Date.ISO8601FormatStyle(includingFractionalSeconds: true)

    /// The form with whole seconds.
    private static let whole = Date.ISO8601FormatStyle()

    /// Writes a timestamp in UTC with milliseconds.
    ///
    /// - Parameter date: The date to write.
    /// - Returns: The timestamp.
    func encode(_ date: Date) -> String {
        date.formatted(Self.fractional)
    }

    /// Reads a timestamp in either form.
    ///
    /// - Parameter text: The timestamp.
    /// - Returns: The date.
    /// - Throws: An error when the text is not an ISO 8601 timestamp.
    func decode(_ text: String) throws -> Date {
        if let date = try? Self.fractional.parse(text) {
            return date
        }
        return try Self.whole.parse(text)
    }
}
