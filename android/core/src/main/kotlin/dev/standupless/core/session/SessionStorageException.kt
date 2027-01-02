package dev.standupless.core.session

/**
 * The stored session could not be read or changed now, which does not mean signed out.
 *
 * The underlying error is left out, so that nothing it quotes can reach a log.
 *
 * @param action what was being done.
 * @param reason the class of the underlying error, or a fixed text.
 */
public class SessionStorageException(action: String, reason: String) :
    Exception("Could not $action the session: $reason")
