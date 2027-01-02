package dev.standupless.core.session

import dev.standupless.api.StanduplessApi

/**
 * One sign-in, with the only API client that acts for it.
 *
 * Signing in again, even as the same person, makes a new one.
 *
 * @property id names this sign-in on this device.
 * @property api calls the API as this account. Once the session is over, its requests go out
 * unsigned.
 * @property store holds the session's tokens.
 */
public class SignedInSession internal constructor(
    public val id: String,
    public val api: StanduplessApi,
    internal val store: SessionStore,
) {
    /**
     * Signs out on this device at once, then ends the session on the server.
     *
     * It waits at most a second and a half for the server. Later tries go on without the caller.
     *
     * @throws SessionStorageException when the session may still be stored on the device. Calling
     * this again tries to remove it again.
     */
    public suspend fun signOut() {
        store.signOut()
    }
}
