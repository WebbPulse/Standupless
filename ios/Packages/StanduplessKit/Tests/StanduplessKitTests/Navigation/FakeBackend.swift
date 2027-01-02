import Foundation
import HTTPTypes
import OpenAPIRuntime
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// Answers API calls with what a test put there, by path.
actor FakeBackend: ClientTransport {
    /// An answer.
    private enum Answer {
        /// A JSON body with status 200.
        case body(Data)

        /// An error status.
        case status(Int)
    }

    /// The paths that were asked for, in order.
    private(set) var log: [String] = []

    /// The answers by path and query.
    private var answers: [String: Answer] = [:]

    /// The paths that get no answer, as when the device is offline.
    private var lost: Set<String> = []

    /// What holds an answer back, by path and query.
    private var gates: [String: Gate] = [:]

    /// Creates the server for one person.
    ///
    /// - Parameters:
    ///   - accountID: The person's identifier.
    ///   - workspaces: The person's workspaces.
    /// - Throws: An error when the answers cannot be written as JSON.
    init(accountID: String = "u1", workspaces: [Components.Schemas.WorkspaceRead]) throws {
        answers["/api/users/me"] = .body(
            try Self.encode(
                Components.Schemas.UserRead(
                    displayName: "Ada",
                    email: "ada@example.com",
                    emailNotifications: true,
                    emailVerified: true,
                    id: accountID,
                    notificationPreferences: .init()
                )
            )
        )
        answers["/api/workspaces"] = .body(
            try Self.encode(Components.Schemas.WorkspaceListRead(workspaces: workspaces))
        )
    }

    /// Answers a path with a value from now on.
    ///
    /// - Parameters:
    ///   - path: The path and query.
    ///   - value: The value.
    /// - Throws: An error when the value cannot be written as JSON.
    func answer(_ path: String, with value: some Encodable & Sendable) throws {
        answers[path] = .body(try Self.encode(value))
    }

    /// Answers a path with an error status from now on.
    ///
    /// - Parameters:
    ///   - path: The path and query.
    ///   - status: The status.
    func fail(_ path: String, with status: Int) {
        answers[path] = .status(status)
    }

    /// Leaves a path unanswered until it is restored.
    ///
    /// - Parameter path: The path and query.
    func lose(_ path: String) {
        lost.insert(path)
    }

    /// Answers a lost path again.
    ///
    /// - Parameter path: The path and query.
    func restore(_ path: String) {
        lost.remove(path)
    }

    /// Holds the answers to a path back.
    ///
    /// - Parameters:
    ///   - path: The path and query.
    ///   - gate: What to wait for.
    func hold(_ path: String, at gate: Gate) {
        gates[path] = gate
    }

    /// Answers an API call.
    func send(
        _ request: HTTPRequest,
        body: HTTPBody?,
        baseURL: URL,
        operationID: String
    ) async throws -> (HTTPResponse, HTTPBody?) {
        let path = request.path ?? ""
        log.append(path)
        let answer = answers[path] ?? .status(404)
        await gates[path]?.pass()
        if lost.contains(path) {
            throw URLError(.notConnectedToInternet)
        }
        let json: HTTPFields = [.contentType: "application/json"]
        switch answer {
        case .body(let data):
            return (HTTPResponse(status: .ok, headerFields: json), HTTPBody(data))
        case .status(let code):
            return (HTTPResponse(status: .init(code: code), headerFields: json), HTTPBody("{}"))
        }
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

extension Components.Schemas.WorkspaceRead {
    /// Makes a workspace whose slug is its identifier.
    ///
    /// - Parameters:
    ///   - id: The identifier and slug.
    ///   - retiredSlugs: The slugs it had before.
    ///   - blocked: Why it does not accept the sign-in, if it does not.
    /// - Returns: The workspace.
    static func fake(
        _ id: String,
        retiredSlugs: [String] = [],
        blocked: AuthPolicyReasonPayload? = nil
    ) -> Self {
        Self(
            authPolicyBlocked: blocked != nil,
            authPolicyReason: blocked,
            createdAt: Date(timeIntervalSince1970: 0),
            id: id,
            name: id.capitalized,
            plan: "free",
            retiredSlugs: retiredSlugs,
            slug: id
        )
    }
}

extension Components.Schemas.TeamRead {
    /// Makes a team whose name is its identifier.
    ///
    /// - Parameters:
    ///   - id: The identifier and name.
    ///   - parent: The team above it.
    ///   - isPrivate: Whether only members see it.
    ///   - isMember: Whether the person is in it.
    ///   - isRetired: Whether it is retired.
    /// - Returns: The team.
    static func fake(
        _ id: String,
        parent: String? = nil,
        isPrivate: Bool = false,
        isMember: Bool = false,
        isRetired: Bool = false
    ) -> Self {
        Self(
            createdAt: Date(timeIntervalSince1970: 0),
            estimateScale: "none",
            id: id,
            isMember: isMember,
            keyPrefix: id.uppercased(),
            name: id,
            parentTeamId: parent,
            _private: isPrivate,
            retiredAt: isRetired ? Date(timeIntervalSince1970: 0) : nil,
            updatedAt: Date(timeIntervalSince1970: 0),
            workspaceId: "one"
        )
    }
}

extension Components.Schemas.ProjectRead {
    /// Makes a project whose name is its identifier.
    ///
    /// - Parameter id: The identifier and name.
    /// - Returns: The project.
    static func fake(_ id: String) -> Self {
        Self(
            counts: .init(),
            createdAt: Date(timeIntervalSince1970: 0),
            createdBy: "u1",
            name: id,
            projectId: id,
            status: .inProgress,
            teamId: "t1",
            teamIds: ["t1"],
            updatedAt: Date(timeIntervalSince1970: 0),
            workspaceId: "one"
        )
    }
}
