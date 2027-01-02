import Foundation
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// Covers the sidebar, the project list and the screens of one workspace.
@MainActor
@Suite("Workspace model", .timeLimit(.minutes(1)))
struct WorkspaceModelTests {
    /// The path of the workspace's teams.
    private let teamsPath = "/api/workspaces/one/teams"

    /// The path of the first page of projects.
    private let projectsPath = "/api/workspaces/one/projects?limit=100"

    /// Answers for a person in one workspace.
    private let backend: FakeBackend

    /// Creates the server.
    ///
    /// - Throws: An error when its answers cannot be made.
    init() throws {
        backend = try FakeBackend(workspaces: [.fake("one")])
    }

    /// Signs in and opens the workspace.
    ///
    /// - Returns: The workspace.
    /// - Throws: An error when it did not open.
    private func open() async throws -> WorkspaceModel {
        try #require(try await AppHarness(backend: backend).signIn().workspace)
    }

    /// The same rules as the web's sidebar.
    @Test("Lists the teams the person can use, sub-teams under their parent")
    func listsTeams() async throws {
        try await backend.answer(
            teamsPath,
            with: Components.Schemas.TeamListRead(teams: [
                .fake("child", parent: "parent"),
                .fake("first"),
                .fake("hidden", isPrivate: true),
                .fake("parent"),
                .fake("joined", isPrivate: true, isMember: true),
                .fake("retired", isRetired: true),
                .fake("orphan", parent: "hidden"),
            ])
        )
        let workspace = try await open()
        await workspace.teams.load()
        let teams = try #require(workspace.teams.value)
        #expect(teams.map(\.name) == ["first", "parent", "child", "joined", "orphan"])
        #expect(teams.filter(\.isSubTeam).map(\.name) == ["child"])
    }

    /// A failed reload keeps the list, and the next one clears the failure.
    @Test("Keeps what it has when a reload fails")
    func keepsValue() async throws {
        let teams = Components.Schemas.TeamListRead(teams: [.fake("first")])
        try await backend.answer(teamsPath, with: teams)
        let workspace = try await open()
        await workspace.teams.load()

        await backend.fail(teamsPath, with: 500)
        await workspace.teams.load()
        #expect(workspace.teams.failure == .unexpected)
        #expect(workspace.teams.value?.count == 1)

        try await backend.answer(teamsPath, with: teams)
        await workspace.teams.load()
        #expect(workspace.teams.failure == nil)
    }

    /// Two views that ask at once cause one request.
    @Test("Joins a load that is under way")
    func joinsLoad() async throws {
        try await backend.answer(teamsPath, with: Components.Schemas.TeamListRead(teams: []))
        let workspace = try await open()
        let gate = Gate()
        await backend.hold(teamsPath, at: gate)
        async let first: Void = workspace.teams.load()
        await gate.arrival()
        async let second: Void = workspace.teams.load()
        await gate.open()
        _ = await (first, second)
        #expect(await backend.log.filter { $0 == teamsPath }.count == 1)
    }

    /// A project that moves between pages while they are read comes twice.
    @Test("Reads every page of projects and lists each project once")
    func readsPages() async throws {
        try await backend.answer(
            projectsPath,
            with: Components.Schemas.ProjectListRead(
                nextCursor: "c2",
                projects: [.fake("p1"), .fake("p2")]
            )
        )
        try await backend.answer(
            "/api/workspaces/one/projects?cursor=c2&limit=100",
            with: Components.Schemas.ProjectListRead(projects: [.fake("p2"), .fake("p3")])
        )
        let workspace = try await open()
        await workspace.projects.load()
        #expect(workspace.projects.value?.map(\.id) == ["p1", "p2", "p3"])
        #expect(workspace.projects.value?.first?.status == "In progress")
    }

    /// A list that is cut short must not pass for a whole one.
    @Test("Fails when a page of projects is missing")
    func failsOnMissingPage() async throws {
        try await backend.answer(
            projectsPath,
            with: Components.Schemas.ProjectListRead(nextCursor: "c2", projects: [.fake("p1")])
        )
        await backend.lose("/api/workspaces/one/projects?cursor=c2&limit=100")
        let workspace = try await open()
        await workspace.projects.load()
        #expect(workspace.projects.value == nil)
        #expect(workspace.projects.failure == .unreachable)
    }

    /// Another sidebar row starts with its own screen.
    @Test("Closes the screens on top when another row is chosen")
    func closesScreens() async throws {
        let workspace = try await open()
        workspace.open(.inbox(workspace: "one", notification: "7"))
        workspace.path = [.issue(key: "STUP-1")]
        workspace.destination = .projects
        #expect(workspace.path.isEmpty)
        #expect(workspace.notification == nil)
    }

    /// A link shows its place even when a web page is open over the app.
    @Test("Closes the web page when a link is followed")
    func closesWebPage() async throws {
        let workspace = try await open()
        workspace.destination = .projects
        workspace.webPage = .roadmap
        workspace.open(.issue(workspace: "one", key: "STUP-1"))
        #expect(workspace.webPage == nil)
        #expect(workspace.destination == .projects)
        #expect(workspace.path == [.issue(key: "STUP-1")])
    }
}
