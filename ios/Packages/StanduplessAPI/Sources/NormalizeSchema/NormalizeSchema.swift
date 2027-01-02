import Foundation

/// Rewrites an OpenAPI document so the Swift generator keeps its nullable values, then runs the
/// generator on the result.
@main
struct NormalizeSchema {
    /// Reads the first argument, writes the second, and runs the rest as a command.
    ///
    /// - Throws: ``NormalizeSchemaError`` or a file error when either step fails.
    static func main() throws {
        let arguments = CommandLine.arguments
        guard arguments.count > 3 else {
            throw NormalizeSchemaError.usage
        }
        let document = try Data(contentsOf: URL(filePath: arguments[1]))
        try SchemaNormalizer().normalize(document).write(to: URL(filePath: arguments[2]))

        let generator = try Process.run(
            URL(filePath: arguments[3]),
            arguments: Array(arguments.dropFirst(4))
        )
        generator.waitUntilExit()
        guard generator.terminationStatus == 0 else {
            throw NormalizeSchemaError.generatorFailed(status: generator.terminationStatus)
        }
    }
}

/// A reason the client could not be generated.
enum NormalizeSchemaError: Error {
    /// The tool was not given an input, an output and a command.
    case usage

    /// The generator refused the schema and said why on its own error output.
    case generatorFailed(status: Int32)
}
