package dev.standupless.core.session

import dev.standupless.api.RefreshToken

/**
 * A signed-in session in the form that outlives the app's process.
 *
 * @property id names this sign-in on this device, and means nothing to the server.
 * @property refreshToken the token that keeps the session going.
 */
public class StoredSession(public val id: String, public val refreshToken: RefreshToken)
