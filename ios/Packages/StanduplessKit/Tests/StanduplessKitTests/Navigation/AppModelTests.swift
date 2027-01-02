import Foundation
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// Covers what the app shows at launch, at sign-in and at sign-out.
@MainActor
@Suite("App model", .timeLimit(.minutes(1)))
struct AppModelTests {
    /// Answers for a person in one workspace.
    private let backend: FakeBackend

    /// The app.
    private let app: AppHarness

    /// Creates the app.
    ///
    /// - Throws: An error when the app cannot be made.
    init() throws {
        backend = try FakeBackend(workspaces: [.fake("one")])
        app = try AppHarness(backend: backend)
    }

    /// Without a saved session there is only sign-in.
    @Test("Shows sign-in when nobody is signed in")
    func startsSignedOut() {
        app.model.start()
        guard case .signedOut = app.model.phase else {
            Issue.record("Sign-in does not show")
            return
        }
    }

    /// A locked device must not look like a sign-out.
    @Test("Offers a retry when the saved session cannot be read")
    func retriesVault() throws {
        _ = try app.makeSession()
        app.vault.setFails(true)
        app.model.start()
        guard case .unreadable = app.model.phase else {
            Issue.record("The failure does not show")
            return
        }

        app.vault.setFails(false)
        app.model.start()
        #expect(app.account?.id == app.vault.stored?.id)
    }

    /// The view asks again each time the app becomes active. A second restore would make a second
    /// store that uses the same refresh token, which ends the session.
    @Test("Restores the session once per launch")
    func startsOnce() async throws {
        _ = try app.makeSession()
        app.model.start()
        let first = try #require(app.account)
        app.model.start()
        #expect(app.account === first)
        #expect(app.reads.loads == 1)

        await app.model.signOut()
        app.model.start()
        #expect(app.account == nil)
        #expect(app.reads.loads == 1)
    }

    /// Sign-in shows only once the old session is gone from the device.
    @Test("Signs the old session out before the next sign-in")
    func signsOutFirst() async throws {
        let first = try await app.signIn()
        app.model.start()
        #expect(app.account === first)

        await app.model.signOut()
        #expect(app.account == nil)
        #expect(app.vault.stored == nil)
        #expect(await app.sessions.log == ["logout r0"])

        let second = try await app.signIn()
        #expect(second.id != first.id)
        #expect(app.vault.stored?.id == second.id)
    }

    /// Sign-out shows sign-in and removes the session.
    @Test("Signs out")
    func signsOut() async throws {
        _ = try await app.signIn()
        await app.model.signOut()
        #expect(app.account == nil)
        #expect(app.vault.stored == nil)
        #expect(app.model.leftoverSession == nil)
    }

    /// A session that could not be removed is reported, and can be removed later.
    @Test("Reports a session that stays on the device")
    func reportsLeftover() async throws {
        let id = try await app.signIn().id
        app.vault.setFails(true)
        await app.model.signOut()
        #expect(app.account == nil)
        #expect(app.model.leftoverSession == id)

        app.model.removeLeftoverSession()
        #expect(app.model.leftoverSession == id)

        app.vault.setFails(false)
        app.model.removeLeftoverSession()
        #expect(app.model.leftoverSession == nil)
        #expect(app.vault.stored == nil)
    }

    /// The end of an earlier session must not sign out the person on screen.
    @Test("Ignores the end of a session that is not on screen")
    func ignoresOtherSession() async throws {
        let earlier = try app.makeSession()
        let account = try await app.signIn()
        try await earlier.signOut(push: nil)
        #expect(app.account === account)
    }

    /// A session can end before sign-in hands it over.
    @Test("Does not show a session that already ended")
    func ignoresEndedSession() async throws {
        app.model.start()
        let session = try app.makeSession()
        try await session.signOut(push: nil)
        app.model.signedIn(session)
        #expect(app.account == nil)
    }

    /// A link opened before sign-in leads to its place afterwards.
    @Test("Keeps a link until somebody is signed in")
    func keepsLink() async throws {
        app.model.start()
        await app.model.open(pushPath: "/w/one/issues/STUP-1")
        let account = try await app.signIn()
        while account.workspace?.path.isEmpty != false {
            await Task.yield()
        }
        #expect(account.workspace?.path == [.issue(key: "STUP-1")])
    }

    /// Only links on the build's host do anything.
    @Test("Opens universal links on its own host only")
    func opensLinks() async throws {
        let account = try await app.signIn()
        await app.model.open(try #require(URL(string: "https://evil.example/w/one/inbox")))
        #expect(account.workspace?.destination == nil)
        await app.model.open(try #require(URL(string: "https://standupless.dev/w/one/inbox?n=7")))
        #expect(account.workspace?.destination == .inbox)
        #expect(account.workspace?.notification == "7")
    }
}
