import Foundation
import StanduplessAPI
import Testing

@testable import StanduplessKit

/// Covers that one account's web data is gone before the next account can sign in.
@MainActor
@Suite("Web data clearing", .timeLimit(.minutes(1)))
struct WebDataClearingTests {
    /// The app, whose clearing waits until the test lets it finish.
    private let app: AppHarness

    /// Creates the app.
    ///
    /// - Throws: An error when the app cannot be made.
    init() throws {
        app = try AppHarness(
            backend: try FakeBackend(workspaces: [.fake("one")]),
            holdsClearing: true
        )
    }

    /// The account's screens close at once, and sign-in waits.
    @Test("Clears once after a sign-out, before sign-in shows")
    func clearsAfterSignOut() async throws {
        _ = try await app.signIn()
        #expect(await app.clearing.arrivals == 0)

        await app.model.signOut()
        try await expectOneClearing()
    }

    /// The server can end a session while the app is in use.
    @Test("Clears once after the server ended the session, before sign-in shows")
    func clearsAfterRefusal() async throws {
        let token = try #require(RefreshToken(cookie: "wp_refresh=unknown"))
        try app.vault.replace(with: StoredSession(refreshToken: token))
        app.model.start()

        await app.account?.load()
        try await expectOneClearing()
    }

    /// The app can be closed after a session was removed and before its web data was.
    @Test("Clears once at a launch without a session, before sign-in shows")
    func clearsAtLaunch() async throws {
        app.model.start()
        try await expectOneClearing()
    }

    /// The view asks to start each time the app becomes active.
    @Test("Does not read the saved session again while it clears")
    func startsOnce() async {
        app.model.start()
        app.model.start()
        #expect(app.isClearing)
        #expect(app.reads.loads == 1)

        await app.clearing.open()
        await app.finishClearing()
        #expect(await app.clearing.arrivals == 1)
    }

    /// The person has to learn that their sign-in is still on the device.
    @Test("Reports a session that stays on the device while it clears")
    func reportsLeftover() async throws {
        let id = try await app.signIn().id
        app.vault.setFails(true)
        await app.model.signOut()
        #expect(app.isClearing)
        #expect(app.model.leftoverSession == id)
    }

    /// A sign-in that finishes meanwhile must neither be lost nor see the old web data.
    @Test("Shows a new account only after it cleared")
    func holdsNewAccount() async throws {
        _ = try await app.signIn()
        await app.model.signOut()
        let next = try app.makeSession()
        app.model.signedIn(next)
        #expect(app.isClearing)

        await app.clearing.open()
        await app.finishClearing()
        #expect(app.account?.id == next.id)
    }

    /// A session that is over must not show just because it had to wait.
    @Test("Shows sign-in when the new session ended while it cleared")
    func dropsEndedNewAccount() async throws {
        _ = try await app.signIn()
        await app.model.signOut()
        let next = try app.makeSession()
        app.model.signedIn(next)
        try await next.signOut(push: nil)
        #expect(app.isClearing)

        await app.clearing.open()
        await app.finishClearing()
        #expect(app.offersSignIn)
        #expect(app.account == nil)
    }

    /// Checks that sign-in waits for the clearing, and that it runs once.
    ///
    /// - Throws: An error when the app is not clearing.
    private func expectOneClearing() async throws {
        try #require(app.isClearing)
        await app.clearing.arrival()
        #expect(app.isClearing)

        await app.clearing.open()
        await app.finishClearing()
        #expect(app.offersSignIn)
        #expect(await app.clearing.arrivals == 1)
    }
}
