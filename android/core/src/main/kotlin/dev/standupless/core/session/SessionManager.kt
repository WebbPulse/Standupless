package dev.standupless.core.session

import dev.standupless.api.ApiServer
import dev.standupless.api.RefreshToken
import dev.standupless.api.SessionApi
import dev.standupless.api.SessionService
import dev.standupless.api.StanduplessApi
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/**
 * Knows who is signed in, and makes sure that each session is opened only once.
 *
 * Use one for the whole app.
 *
 * @param server the API that sessions belong to.
 * @param vault where the session is kept between launches.
 * @param guard keeps the app running while a refresh is under way.
 * @param service refreshes and ends sessions on the server.
 */
public class SessionManager(
    private val server: ApiServer,
    private val vault: SessionVault,
    private val guard: RefreshGuard,
    private val service: SessionService = SessionApi(server),
) {
    private val changes: Mutex = Mutex()
    private val active: MutableStateFlow<SignedInSession?> = MutableStateFlow(null)

    /** The session under way, or `null` before [restore] and when nobody is signed in. */
    public val current: StateFlow<SignedInSession?> = active.asStateFlow()

    /**
     * Picks up the session from the last launch.
     *
     * @return the session, or `null` when the person has to sign in.
     * @throws SessionStorageException when it cannot be read now, which does not mean signed out.
     * Offer to try again and to sign in, because [signIn] works even then.
     */
    public suspend fun restore(): SignedInSession? = changes.withLock {
        active.value ?: withContext(Dispatchers.IO) { vault.load() }?.let { open(it, null) }
    }

    /**
     * Starts a session from the tokens of a sign-in, and signs any earlier one out.
     *
     * That includes a stored one that was never restored. A new session that cannot be saved is
     * signed out on the server too, so that none is left there that nobody can end.
     *
     * @param accessToken the access token from the sign-in's answer.
     * @param refreshToken the refresh token from the sign-in's answer.
     * @return the session.
     * @throws SessionStorageException when the session could not be saved.
     */
    public suspend fun signIn(accessToken: String, refreshToken: RefreshToken): SignedInSession =
        changes.withLock {
            val session = StoredSession(UUID.randomUUID().toString(), refreshToken)
            signOut {
                active.value?.store
                    ?: withContext(Dispatchers.IO) { vault.load() }?.let { storeFor(it, null) }
            }
            try {
                withContext(Dispatchers.IO) { vault.replace(session) }
            } catch (error: SessionStorageException) {
                signOut { storeFor(session, null) }
                throw error
            }
            open(session, accessToken)
        }

    /**
     * Signs a session out as far as possible.
     *
     * A session that cannot be read cannot be signed out. One that stays stored is about to be
     * replaced, or was never whole.
     *
     * @param find finds the session's store, or `null` when there is no session.
     */
    private suspend fun signOut(find: suspend () -> SessionStore?) {
        try {
            find()?.signOut()
        } catch (_: SessionStorageException) {
            return
        }
    }

    /**
     * Opens a session and makes it the current one until it is over.
     *
     * @param session the session, which is already in the vault.
     * @param accessToken the access token that came with the sign-in, if it just happened.
     * @return the session.
     */
    private fun open(session: StoredSession, accessToken: String?): SignedInSession {
        val store = storeFor(session, accessToken)
        val api = StanduplessApi(server, session.id, store)
        return SignedInSession(session.id, api, store).also { opened -> active.value = opened }
    }

    /**
     * Creates what holds a session's tokens.
     *
     * @param session the session.
     * @param accessToken its access token, if there is one yet.
     * @return the store, which stops being the current session's once it is over.
     */
    private fun storeFor(session: StoredSession, accessToken: String?): SessionStore =
        SessionStore(session, accessToken, service, vault, guard) {
            active.update { current -> current?.takeUnless { it.id == session.id } }
        }
}
