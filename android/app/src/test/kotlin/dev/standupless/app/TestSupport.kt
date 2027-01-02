package dev.standupless.app

import android.webkit.CookieManager
import dev.standupless.api.ApiServer
import dev.standupless.api.Handoff
import dev.standupless.api.HandoffException
import dev.standupless.api.RefreshAnswer
import dev.standupless.api.RefreshToken
import dev.standupless.api.SessionService
import dev.standupless.api.SignInTokens
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.time.Duration

/** The class that only staging builds may contain. */
internal const val STAGING_GATE_CLASS: String = "dev.standupless.app.StagingGate"

/** The app with the staging gate open, if the build has one, and without the network. */
internal class TestApplication : StanduplessApplication() {
    /** What the app signs in with. */
    val service: FakeService = FakeService()

    override fun onCreate() {
        addGateCookies()
        super.onCreate()
    }

    override fun connect(server: ApiServer): SessionService = service
}

/** A service that refuses every code. */
internal class FakeService : SessionService {
    /** The codes that it was given. */
    val redeemed: MutableList<Handoff> = CopyOnWriteArrayList()

    override suspend fun redeem(handoff: Handoff): SignInTokens {
        redeemed += handoff
        throw HandoffException.CodeRefused()
    }

    override suspend fun refresh(token: RefreshToken, timeout: Duration): RefreshAnswer =
        error("Unexpected refresh")

    override suspend fun signOut(token: RefreshToken): Boolean = error("Unexpected sign-out")
}

/** Leaves the cookies that the staging gate's page sets. */
internal fun addGateCookies() {
    val names = listOf("Hash-Algorithm", "Key-Pair-Id", "Policy", "Signature")
    val cookies = CookieManager.getInstance()
    names.forEach { name ->
        cookies.setCookie("${buildEnvironment.apiBaseUrl}/", "CloudFront-$name=test")
    }
}
