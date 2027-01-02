import Foundation
import HTTPTypes
import OpenAPIRuntime

/// Answers requests from a closure and remembers what was sent.
actor StubTransport: ClientTransport {
    /// What to answer with: a status and a JSON body.
    typealias Answer = (status: HTTPResponse.Status, json: String)

    /// The requests so far, in order.
    private(set) var requests: [HTTPRequest] = []

    /// Decides the answer to each request.
    private let answer: @Sendable (HTTPRequest) async -> Answer

    /// Creates a transport.
    ///
    /// - Parameter answer: Decides the answer to each request.
    init(answer: @escaping @Sendable (HTTPRequest) async -> Answer) {
        self.answer = answer
    }

    /// The `Authorization` header of each request so far.
    var authorizations: [String?] {
        requests.map { $0.headerFields[.authorization] }
    }

    /// Records a request and answers it.
    ///
    /// - Parameters:
    ///   - request: The request.
    ///   - body: The request's body, which is not used.
    ///   - baseURL: The server the request is for, which is not used.
    ///   - operationID: The operation, which is not used.
    /// - Returns: The answer as a JSON response.
    func send(
        _ request: HTTPRequest,
        body: HTTPBody?,
        baseURL: URL,
        operationID: String
    ) async -> (HTTPResponse, HTTPBody?) {
        requests.append(request)
        let (status, json) = await answer(request)
        let response = HTTPResponse(
            status: status,
            headerFields: [.contentType: "application/json"]
        )
        return (response, HTTPBody(json))
    }
}
