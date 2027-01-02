package dev.standupless.core.session

/** Keeps the signed-in session between launches. Its functions block, so call them off the UI. */
public interface SessionVault {
    /**
     * Reads the session. One that can never be read again is removed.
     *
     * @return the session, or `null` when the person has to sign in.
     * @throws SessionStorageException when it cannot be read now, which does not mean signed out.
     */
    public fun load(): StoredSession?

    /**
     * Saves a new sign-in and removes any earlier one, even one that cannot be read.
     *
     * @param session the new session.
     * @throws SessionStorageException when it was not saved.
     */
    public fun replace(session: StoredSession)

    /**
     * Saves a session's new token, if that session is still the stored one.
     *
     * It fails otherwise, so that a late answer for one account cannot overwrite the next one.
     *
     * @param session the session with its new token.
     * @throws SessionStorageException when it was not saved.
     */
    public fun update(session: StoredSession)

    /**
     * Removes one session and leaves any other alone.
     *
     * @param id the session to remove.
     * @throws SessionStorageException when it may still be there.
     */
    public fun remove(id: String)
}
