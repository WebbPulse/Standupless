import Foundation
import Testing

@testable import NormalizeSchema

/// Covers the rewrite that keeps nullable values in the generated client.
@Suite("Schema normalizer")
struct SchemaNormalizerTests {
    /// Each pair is a document and what it must become.
    @Test(
        "Makes nullable values optional",
        arguments: [
            (
                #"{"properties":{"a":{"anyOf":[{"type":"string"},{"type":"null"}],"title":"A"}}}"#,
                #"{"properties":{"a":{"title":"A","type":"string"}}}"#
            ),
            (
                ##"{"properties":{"a":{"anyOf":[{"$ref":"#/b"},{"type":"null"}],"title":"A"}}}"##,
                ##"{"properties":{"a":{"$ref":"#/b"}}}"##
            ),
            (
                #"{"properties":{"a":{"anyOf":[{"$ref":"b"},{"$ref":"c"},{"type":"null"}]}}}"#,
                #"{"properties":{"a":{"anyOf":[{"$ref":"b"},{"$ref":"c"}]}}}"#
            ),
            (
                #"{"in":"query","schema":{"anyOf":[{"type":"string"},{"type":"null"}]}}"#,
                #"{"in":"query","schema":{"type":"string"}}"#
            ),
        ]
    )
    func makesNullableValuesOptional(document: String, expected: String) throws {
        #expect(try normalize(document) == expected)
    }

    /// A key that may hold `null` cannot stay required once `null` is gone.
    @Test("Stops requiring nullable properties only")
    func relaxesRequired() throws {
        let document = """
            {"properties":{"a":{"anyOf":[{"type":"string"},{"type":"null"}]},\
            "b":{"type":"string"}},"required":["a","b"]}
            """

        #expect(
            try normalize(document)
                == #"{"properties":{"a":{"type":"string"},"b":{"type":"string"}},"required":["b"]}"#
        )
    }

    /// A list that holds `null` is not the same as a list that is missing.
    @Test(
        "Leaves everything else alone",
        arguments: [
            #"{"items":{"anyOf":[{"type":"string"},{"type":"null"}]}}"#,
            #"{"properties":{"a":{"anyOf":[{"type":"string"},{"$ref":"b"}]}},"required":["a"]}"#,
            #"{"maxLength":64,"nested":[true,1.5,null,"text"]}"#,
        ]
    )
    func leavesOtherValuesAlone(document: String) throws {
        #expect(try normalize(document) == document)
    }

    /// Normalizes a document written as text.
    ///
    /// - Parameter document: The document.
    /// - Returns: The normalized document.
    /// - Throws: An error when the document is not valid JSON.
    private func normalize(_ document: String) throws -> String {
        let normalized = try SchemaNormalizer().normalize(Data(document.utf8))
        return try #require(String(bytes: normalized, encoding: .utf8))
    }
}
