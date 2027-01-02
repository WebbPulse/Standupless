import Foundation

/// Turns nullable properties and parameters into optional ones.
///
/// Pydantic writes an optional value as `anyOf` of its type and `null`. The Swift generator has no
/// type for `null` and leaves the whole property out. A Swift optional reads a missing key and
/// a `null` the same way, so the `null` is dropped and the property is no longer required.
struct SchemaNormalizer {
    /// Normalizes a whole OpenAPI document.
    ///
    /// - Parameter document: The document as JSON.
    /// - Returns: The normalized document as JSON with sorted keys.
    /// - Throws: An error when the document is not valid JSON.
    func normalize(_ document: Data) throws -> Data {
        try JSONSerialization.data(
            withJSONObject: normalized(JSONSerialization.jsonObject(with: document)),
            options: [.sortedKeys, .withoutEscapingSlashes]
        )
    }

    /// Normalizes one JSON value and everything inside it.
    ///
    /// - Parameter value: Any part of the document.
    /// - Returns: The same part with its nullable properties and parameters made optional.
    private func normalized(_ value: Any) -> Any {
        if let array = value as? [Any] {
            return array.map(normalized)
        }
        guard var object = value as? [String: Any] else {
            return value
        }
        if let properties = object["properties"] as? [String: Any] {
            if let required = object["required"] as? [String] {
                let kept = required.filter { withoutNull(properties[$0]) == nil }
                object["required"] = kept.isEmpty ? nil : kept
            }
            object["properties"] = properties.mapValues { withoutNull($0) ?? $0 }
        }
        if object["in"] is String, let schema = withoutNull(object["schema"]) {
            object["schema"] = schema
        }
        return object.mapValues(normalized)
    }

    /// Removes `null` from a schema's alternatives.
    ///
    /// - Parameter value: A property's or a parameter's schema.
    /// - Returns: The schema without `null`, or `nil` when it did not allow `null`.
    private func withoutNull(_ value: Any?) -> [String: Any]? {
        guard
            var schema = value as? [String: Any],
            let alternatives = schema["anyOf"] as? [[String: Any]]
        else {
            return nil
        }
        let remaining = alternatives.filter { $0["type"] as? String != "null" }
        guard remaining.count < alternatives.count else {
            return nil
        }
        guard remaining.count == 1, let only = remaining.first else {
            schema["anyOf"] = remaining
            return schema
        }
        if only["$ref"] != nil {
            return only
        }
        schema["anyOf"] = nil
        return only.merging(schema) { _, outer in outer }
    }
}
