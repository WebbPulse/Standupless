import Foundation
import OpenAPIRuntime
import StanduplessAPI

/// One sign-in, with the only API client that acts for it.
///
/// Signing in again, even as the same person, makes a new one. Never move a client or a store
/// from one sign-in to another.
public struct SignedInSession: Identifiable, Sendable {
    /// Names this sign-in on this device. Signing in again makes a new one.
    public let id: UUID

    /// Calls the API as this account. Once the session is over, its requests go out unsigned.
    public let client: Client

    /// Holds the session's tokens.
    private let store: SessionStore

    /// Sends the API requests, or `nil` to use the network.
    private let transport: (any ClientTransport)?

    /// The server this session belongs to.
    private let server: APIServer

    /// Creates the session's store and client.
    ///
    /// - Parameters:
    ///   - session: The session, which is already in the vault.
    ///   - accessToken: The access token that came with the sign-in, if it just happened.
    ///   - services: What the session runs on.
    private init(session: StoredSession, accessToken: Secret?, services: SessionServices) {
        id = session.id
        store = SessionStore(
            session: session,
            accessToken: accessToken,
            api: services.api,
            vault: services.vault,
            onEnd: services.onEnd
        )
        server = services.api.server
        transport = services.transport
        client = Client(server: server, tokens: store, transport: transport)
    }

    /// Starts a session from the tokens of a sign-in, in place of any earlier one.
    ///
    /// Sign the earlier session out first, so that its server side and saved data go too.
    ///
    /// - Parameters:
    ///   - refreshToken: The refresh token from the sign-in's answer.
    ///   - accessToken: The access token from the sign-in's answer.
    ///   - services: What the session runs on.
    /// - Returns: The session.
    /// - Throws: The vault's error when the session could not be saved.
    public static func start(
        refreshToken: RefreshToken,
        accessToken: Secret,
        services: SessionServices
    ) throws -> Self {
        let session = StoredSession(refreshToken: refreshToken)
        try services.vault.replace(with: session)
        return Self(session: session, accessToken: accessToken, services: services)
    }

    /// Picks up the session from the last launch. Call it once per launch.
    ///
    /// - Parameter services: What the session runs on.
    /// - Returns: The session, or `nil` when nobody is signed in.
    /// - Throws: The vault's error when it cannot be read now, which does not mean signed out.
    public static func restore(services: SessionServices) throws -> Self? {
        try services.vault.load().map {
            Self(session: $0, accessToken: nil, services: services)
        }
    }

    /// Signs out on this device at once, then stops push and ends the session on the server.
    ///
    /// It waits at most a second and a half for the server and ignores its failures.
    ///
    /// - Parameter push: The phone's push registration, if it has one.
    /// - Throws: The vault's error when the session may still be stored on the device.
    public func signOut(push: PushRegistration?) async throws {
        try await store.signOut { [server, transport] tokens in
            guard let push else {
                return
            }
            let client = Client(server: server, tokens: tokens, transport: transport)
            _ =
                try? await client
                .unregisterPushDeviceApiWorkspacesWorkspaceIdInboxDevicesUnregisterPost(
                    path: .init(workspaceId: push.workspaceID),
                    body: .json(.init(token: push.deviceToken.value))
                )
        }
    }
}

/// What a session runs on.
public struct SessionServices: Sendable {
    /// Handles the end of the sign-in with the given ``SignedInSession/id``.
    public typealias EndHandler = @Sendable (_ id: UUID) async -> Void

    /// Refreshes and ends sessions on the server.
    let api: SessionAPI

    /// Where the session is kept between launches.
    let vault: any SessionVault

    /// Sends the API requests, or `nil` to use the network.
    let transport: (any ClientTransport)?

    /// Called once when a session is over.
    let onEnd: EndHandler

    /// Gathers what a session runs on.
    ///
    /// - Parameters:
    ///   - api: Refreshes and ends sessions on the server.
    ///   - vault: Where the session is kept between launches.
    ///   - transport: What sends the API requests. Leave it out to use the network.
    ///   - onEnd: Called once when a session is over, whether the person signed out or the server
    ///     ended it. Remove the account's saved data here, and show sign-in if that session is
    ///     still the one on screen.
    public init(
        api: SessionAPI,
        vault: any SessionVault,
        transport: (any ClientTransport)? = nil,
        onEnd: @escaping EndHandler
    ) {
        self.api = api
        self.vault = vault
        self.transport = transport
        self.onEnd = onEnd
    }
}

/// Where this phone's push notifications are registered.
public struct PushRegistration: Equatable, Sendable {
    /// The workspace the phone was registered in.
    public let workspaceID: String

    /// The token that Apple gave the phone.
    public let deviceToken: Secret

    /// Creates a registration.
    ///
    /// - Parameters:
    ///   - workspaceID: The workspace the phone was registered in.
    ///   - deviceToken: The token that Apple gave the phone.
    public init(workspaceID: String, deviceToken: Secret) {
        self.workspaceID = workspaceID
        self.deviceToken = deviceToken
    }
}
