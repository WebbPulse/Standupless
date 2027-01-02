import Foundation
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// Covers loading, switching and remembering workspaces.
@MainActor
@Suite("Account model", .timeLimit(.minutes(1)))
struct AccountModelTests {
    /// The path of the first workspace's teams.
    private let teamsPath = "/api/workspaces/one/teams"

    /// Answers for a person in two workspaces.
    private let backend: FakeBackend

    /// The app.
    private let app: AppHarness

    /// Creates the app.
    ///
    /// - Throws: An error when the app cannot be made.
    init() throws {
        backend = try FakeBackend(workspaces: [.fake("one"), .fake("two", retiredSlugs: ["old"])])
        app = try AppHarness(backend: backend)
    }

    /// The teams of one workspace arrive after the switch to another one.
    @Test("Never shows a late answer in the next workspace")
    func dropsLateAnswer() async throws {
        try await backend.answer(
            teamsPath,
            with: Components.Schemas.TeamListRead(teams: [.fake("secret")])
        )
        try await backend.answer(
            "/api/workspaces/two/teams",
            with: Components.Schemas.TeamListRead(teams: [.fake("open")])
        )
        let account = try await app.signIn()
        let first = try #require(account.workspace)
        first.destination = .team("secret")
        let gate = Gate()
        await backend.hold(teamsPath, at: gate)
        async let late: Void = first.teams.load()
        await gate.arrival()

        account.switchWorkspace(to: "two")
        let second = try #require(account.workspace)
        await second.teams.load()
        await gate.open()
        await late

        #expect(account.workspace === second)
        #expect(second.teams.value?.map(\.name) == ["open"])
        #expect(second.destination == nil)
        #expect(first.teams.value?.map(\.name) == ["secret"])
    }

    /// Going back starts afresh instead of showing what was held before.
    @Test("Keeps nothing of a workspace after a switch")
    func startsAfresh() async throws {
        let account = try await app.signIn()
        let first = try #require(account.workspace)
        account.switchWorkspace(to: "two")
        account.switchWorkspace(to: "one")
        #expect(account.workspace?.id == "one")
        #expect(account.workspace !== first)
    }

    /// Choosing the workspace on screen keeps its screens.
    @Test("Ignores a switch to the workspace on screen or to an unknown one")
    func ignoresSwitch() async throws {
        let account = try await app.signIn()
        let first = try #require(account.workspace)
        account.switchWorkspace(to: "one")
        account.switchWorkspace(to: "nowhere")
        #expect(account.workspace === first)
    }

    /// Each account comes back to its own workspace.
    @Test("Remembers the last workspace of each account")
    func remembersWorkspace() async throws {
        let defaults = try AppHarness.emptyDefaults()
        let first = try await AppHarness(backend: backend, defaults: defaults).signIn()
        #expect(first.workspace?.id == "one")
        first.switchWorkspace(to: "two")

        let again = try await AppHarness(backend: backend, defaults: defaults).signIn()
        #expect(again.workspace?.id == "two")

        let other = try FakeBackend(accountID: "u2", workspaces: [.fake("one"), .fake("two")])
        let otherAccount = try await AppHarness(backend: other, defaults: defaults).signIn()
        #expect(otherAccount.workspace?.id == "one")
    }

    /// A workspace the person left cannot be the one to start in.
    @Test("Starts elsewhere when the last workspace is gone")
    func replacesLostWorkspace() async throws {
        let account = try await app.signIn()
        account.switchWorkspace(to: "two")
        try await backend.answer(
            "/api/workspaces",
            with: Components.Schemas.WorkspaceListRead(workspaces: [.fake("one")])
        )
        await account.refresh()
        #expect(account.workspace?.id == "one")
    }

    /// The first workspace may ask for another sign-in, and the next one may not.
    @Test("Prefers a workspace that accepts the sign-in")
    func skipsBlocked() async throws {
        let backend = try FakeBackend(workspaces: [.fake("one", blocked: .sso), .fake("two")])
        let account = try await AppHarness(backend: backend).signIn()
        #expect(account.workspace?.id == "two")
        #expect(account.workspaces?.first?.block == .singleSignOn)
    }

    /// A person in no workspace is told so, which is not a failure.
    @Test("Shows no workspace when there is none")
    func showsEmpty() async throws {
        let account = try await AppHarness(backend: FakeBackend(workspaces: [])).signIn()
        #expect(account.workspaces?.isEmpty == true)
        #expect(account.workspace == nil)
        #expect(account.failure == nil)
    }

    /// The first load fails, and the retry works.
    @Test("Can be retried after a failure")
    func retries() async throws {
        await backend.lose("/api/users/me")
        let account = try await app.signIn()
        #expect(account.failure == .unreachable)
        #expect(account.workspaces == nil)

        await backend.restore("/api/users/me")
        await account.load()
        #expect(account.failure == nil)
        #expect(account.workspace?.id == "one")
    }

    /// A link switches workspaces, by a slug in use or an earlier one.
    @Test("Follows a link into another workspace", arguments: ["two", "old"])
    func followsLink(slug: String) async throws {
        let account = try await app.signIn()
        await app.model.open(pushPath: "/w/\(slug)/issues/STUP-1")
        #expect(account.workspace?.id == "two")
        #expect(account.workspace?.destination == .myIssues)
        #expect(account.workspace?.path == [.issue(key: "STUP-1")])
        #expect(!account.hasUnopenedLink)
    }

    /// The person may have joined the workspace a moment ago.
    @Test("Looks again for a workspace it does not know")
    func findsNewWorkspace() async throws {
        let account = try await app.signIn()
        try await backend.answer(
            "/api/workspaces",
            with: Components.Schemas.WorkspaceListRead(workspaces: [.fake("one"), .fake("new")])
        )
        await app.model.open(pushPath: "/w/new/inbox")
        #expect(account.workspace?.id == "new")
        #expect(account.workspace?.destination == .inbox)
    }

    /// A link into somebody else's workspace changes nothing but says so.
    @Test("Says when a link cannot be opened")
    func reportsUnknownWorkspace() async throws {
        let account = try await app.signIn()
        let first = account.workspace
        await app.model.open(pushPath: "/w/nowhere/inbox")
        #expect(account.hasUnopenedLink)
        #expect(account.workspace === first)
    }
}
