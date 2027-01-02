package dev.standupless.app

import android.app.Application
import android.os.SystemClock
import dev.standupless.api.ApiServer
import dev.standupless.api.SessionApi
import dev.standupless.api.SessionService
import dev.standupless.app.navigation.DeviceLastWorkspaces
import dev.standupless.core.navigation.Accounts
import dev.standupless.core.session.KeystoreSessionVault
import dev.standupless.core.session.ServiceRefreshGuard
import dev.standupless.core.session.SessionManager
import dev.standupless.core.signin.SignIn

/** Holds what the whole app shares, for as long as its process runs. */
internal open class StanduplessApplication : Application() {
    /** Knows who is signed in. */
    lateinit var sessions: SessionManager
        private set

    /** Signs people in. */
    lateinit var signIn: SignIn
        private set

    /** Holds the signed-in account and its workspaces. */
    lateinit var accounts: Accounts
        private set

    /** Opens the session from the last launch. */
    override fun onCreate() {
        super.onCreate()
        val server = ApiServer.fromOrigin(buildEnvironment.apiBaseUrl, accessCookies)
        val service = connect(server)
        val guard = ServiceRefreshGuard(this)
        sessions = SessionManager(server, KeystoreSessionVault(this), guard, service)
        signIn = SignIn(buildEnvironment, sessions, service, SystemClock::elapsedRealtime)
        accounts = Accounts(sessions.current, DeviceLastWorkspaces(this))
        signIn.restore()
    }

    /**
     * Chooses what starts and ends sessions.
     *
     * @param server the API that sessions belong to.
     * @return the service.
     */
    protected open fun connect(server: ApiServer): SessionService = SessionApi(server)
}
