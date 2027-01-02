import Foundation
import HTTPTypes
import OpenAPIRuntime
import StanduplessAPI

/// Answers every API call from made-up data, without the network.
struct SampleBackend: ClientTransport {
    /// The JSON answers by path.
    private let answers: [String: Data]

    /// Writes the sample data as the server would.
    ///
    /// - Throws: An error when it cannot be written as JSON.
    init() throws {
        let workspaces = Components.Schemas.WorkspaceRead.samples
        var answers = [
            "/api/users/me": try Self.encode(Components.Schemas.UserRead.sample),
            "/api/workspaces": try Self.encode(
                Components.Schemas.WorkspaceListRead(workspaces: workspaces)
            ),
        ]
        for workspace in workspaces {
            let root = "/api/workspaces/\(workspace.id)"
            answers["\(root)/teams"] = try Self.encode(
                Components.Schemas.TeamListRead(teams: .samples(in: workspace.id))
            )
            answers["\(root)/projects"] = try Self.encode(
                Components.Schemas.ProjectListRead(projects: .samples(in: workspace.id))
            )
        }
        self.answers = answers
    }

    /// Answers an API call, with 404 when there is no sample for it.
    func send(
        _ request: HTTPRequest,
        body: HTTPBody?,
        baseURL: URL,
        operationID: String
    ) async throws -> (HTTPResponse, HTTPBody?) {
        let path = request.path?.split(separator: "?").first.map(String.init) ?? ""
        let answer = answers[path]
        return (
            HTTPResponse(
                status: answer == nil ? .notFound : .ok,
                headerFields: [.contentType: "application/json"]
            ),
            HTTPBody(answer ?? Data("{}".utf8))
        )
    }

    /// Answers the sign-in service's routes with tokens that mean nothing anywhere.
    ///
    /// - Parameter request: The request.
    /// - Returns: The body and the response.
    /// - Throws: An error when the response cannot be made.
    static func answerSignIn(_ request: URLRequest) throws -> (Data, URLResponse) {
        guard
            let url = request.url,
            let response = HTTPURLResponse(
                url: url,
                statusCode: 200,
                httpVersion: nil,
                headerFields: ["Set-Cookie": "wp_refresh=sample"]
            )
        else {
            throw URLError(.badURL)
        }
        return (Data(#"{"access_token":"sample"}"#.utf8), response)
    }

    /// Writes a value as the server does.
    ///
    /// - Parameter value: The value.
    /// - Returns: The JSON.
    /// - Throws: An error when the value cannot be written as JSON.
    private static func encode(_ value: some Encodable) throws -> Data {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        return try encoder.encode(value)
    }
}
