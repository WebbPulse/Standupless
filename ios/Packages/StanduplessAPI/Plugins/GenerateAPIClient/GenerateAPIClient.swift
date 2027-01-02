import Foundation
import PackagePlugin

/// Generates the API client from the backend's schema each time either one changes.
///
/// The schema is normalized first, because the generator leaves out every property that
/// Pydantic writes as `anyOf` with `null`.
@main
struct GenerateAPIClient: BuildToolPlugin {
    /// The files the generator writes for the `types` and `client` modes.
    private static let generatedFiles = [
        "Client.swift",
        "Server.swift",
        "Types.swift",
        "Types+Components.swift",
        "Types+Components+Headers.swift",
        "Types+Components+Parameters.swift",
        "Types+Components+RequestBodies.swift",
        "Types+Components+Responses.swift",
        "Types+Components+Schemas.swift",
        "Types+Operations.swift",
    ]

    /// Describes the step that turns the schema into Swift.
    ///
    /// The schema is a symbolic link to the backend's file. Both locations are inputs: the link so
    /// that it is not bundled as a resource, and the real file so that edits to it are noticed.
    /// It is one command because a declared normalized schema would be bundled into the app.
    ///
    /// - Parameters:
    ///   - context: The package being built and the tools it may run.
    ///   - target: The target that holds the schema and the generator configuration.
    /// - Returns: The command that normalizes the schema and generates from it.
    /// - Throws: ``MissingFile`` when the target does not hold both files.
    func createBuildCommands(context: PluginContext, target: Target) async throws -> [Command] {
        let link = try file(named: "openapi.json", in: target)
        let schema = link.resolvingSymlinksInPath()
        let configuration = try file(named: "openapi-generator-config.yaml", in: target)
        let normalized = context.pluginWorkDirectoryURL.appending(path: "openapi.json")
        let output = context.pluginWorkDirectoryURL.appending(path: "GeneratedSources")
        let generator = try context.tool(named: "swift-openapi-generator").url
        return [
            .buildCommand(
                displayName: "Generating the API client",
                executable: try context.tool(named: "NormalizeSchema").url,
                arguments: [
                    schema.path(percentEncoded: false),
                    normalized.path(percentEncoded: false),
                    generator.path(percentEncoded: false),
                    "generate", normalized.path(percentEncoded: false),
                    "--config", configuration.path(percentEncoded: false),
                    "--output-directory", output.path(percentEncoded: false),
                    "--plugin-source", "build",
                ],
                inputFiles: [link, schema, configuration, generator],
                outputFiles: Self.generatedFiles.map { output.appending(path: $0) }
            )
        ]
    }

    /// Finds one of the target's files.
    ///
    /// - Parameters:
    ///   - name: The file name.
    ///   - target: The target to look in.
    /// - Returns: The location of the file.
    /// - Throws: ``MissingFile`` when the target has no such file.
    private func file(named name: String, in target: Target) throws -> URL {
        guard
            let match = target.sourceModule?.sourceFiles.first(where: {
                $0.url.lastPathComponent == name
            })
        else {
            throw MissingFile(name: name, target: target.name)
        }
        return match.url
    }
}

/// A file the plugin needs that the target does not hold.
struct MissingFile: Error, CustomStringConvertible {
    /// The file name that was looked for.
    let name: String

    /// The target that was searched.
    let target: String

    /// A sentence that names the file and the target.
    var description: String {
        "The target \(target) has no \(name)."
    }
}
