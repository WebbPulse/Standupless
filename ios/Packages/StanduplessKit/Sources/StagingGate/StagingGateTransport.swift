import Foundation
import HTTPTypes
import OpenAPIRuntime

/// Adds the staging gate's cookies to the generated client's requests.
struct StagingGateTransport: ClientTransport {
    /// Has the cookies.
    let gate: StagingGate

    /// Sends the requests.
    let transport: any ClientTransport

    /// Sends a request with the cookies, if it goes to the staging API.
    func send(
        _ request: HTTPRequest,
        body: HTTPBody?,
        baseURL: URL,
        operationID: String
    ) async throws -> (HTTPResponse, HTTPBody?) {
        var request = request
        request.headerFields[.cookie] = gate.cookies(
            addedTo: request.headerFields[.cookie],
            for: baseURL
        )
        return try await transport.send(
            request,
            body: body,
            baseURL: baseURL,
            operationID: operationID
        )
    }
}
