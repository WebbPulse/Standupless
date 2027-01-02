package dev.standupless.core.session

/** Asks Android to keep the app running while a refresh is under way. */
public fun interface RefreshGuard {
    /**
     * Starts to protect the app.
     *
     * It never throws. When Android refuses, the refresh has to go on without protection.
     *
     * @return ends this protection when closed. Closing it again does nothing.
     */
    public fun hold(): AutoCloseable
}
