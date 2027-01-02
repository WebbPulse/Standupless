package dev.standupless.core.session

import dev.standupless.api.Handoff
import dev.standupless.api.RefreshAnswer
import dev.standupless.api.RefreshToken
import dev.standupless.api.SessionService
import dev.standupless.api.SignInTokens
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import kotlin.time.Duration
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertThrows

/**
 * Creates a refresh token.
 *
 * @param value the cookie's value.
 * @return the token.
 */
internal fun refreshToken(value: String): RefreshToken =
    checkNotNull(RefreshToken.parse("wp_refresh=$value"))

/**
 * Creates the answer to a successful refresh.
 *
 * @param name tells the tokens of this answer from others.
 * @return the answer.
 */
internal fun renewed(name: String): RefreshAnswer =
    RefreshAnswer.Renewed("access-$name", refreshToken("refresh-$name"))

/**
 * Runs a call that has to fail.
 *
 * @param T the expected error.
 * @param call the call.
 * @return the error, to look at it further.
 */
internal inline fun <reified T : Throwable> assertFails(noinline call: suspend () -> Unit): T =
    assertThrows(T::class.java) { runBlocking { call() } }

/** Keys in memory, which a test can lose or break. */
internal class FakeKeys : SessionKeys {
    /** The key, or `null` when it is lost. */
    @Volatile
    var key: SecretKey? = null

    /** What looking for the key throws, if anything. */
    @Volatile
    var failure: Exception? = null

    /** What making a key throws, if anything. */
    @Volatile
    var creationFailure: Exception? = null

    override fun find(): SecretKey? {
        failure?.let { error -> throw error }
        return key
    }

    override fun create(): SecretKey {
        creationFailure?.let { error -> throw error }
        val generator = KeyGenerator.getInstance("AES")
        generator.init(256)
        return generator.generateKey().also { created -> key = created }
    }
}

/** Counts the refreshes that keep the app running. */
internal class FakeGuard : RefreshGuard {
    private val holds: AtomicInteger = AtomicInteger()

    /** How many refreshes keep the app running now. */
    val held: Int
        get() = holds.get()

    override fun hold(): AutoCloseable {
        holds.incrementAndGet()
        val isHeld = AtomicBoolean(true)
        return AutoCloseable { if (isHeld.getAndSet(false)) holds.decrementAndGet() }
    }
}

/**
 * A server that a test controls.
 *
 * @param answer answers a refresh, given how many came before it.
 */
internal class FakeServer(
    private val answer: suspend (Int) -> RefreshAnswer = { error("Unexpected refresh") },
) : SessionService {
    /** The codes that were redeemed. */
    val redeemed: MutableList<Handoff> = CopyOnWriteArrayList()

    /** The cookies that refreshes were asked with. */
    val refreshed: MutableList<String> = CopyOnWriteArrayList()

    /** The cookies that were signed out. */
    val signedOut: MutableList<String> = CopyOnWriteArrayList()

    /** Answers a sign-out, after it was written down, with whether it worked. */
    @Volatile
    var onSignOut: suspend () -> Boolean = { true }

    /** Answers a sign-in, after its code was written down. */
    @Volatile
    var onRedeem: suspend () -> SignInTokens = { error("Unexpected sign-in") }

    override suspend fun redeem(handoff: Handoff): SignInTokens {
        redeemed += handoff
        return onRedeem()
    }

    override suspend fun refresh(token: RefreshToken, timeout: Duration): RefreshAnswer {
        refreshed += token.cookie
        return answer(refreshed.size - 1)
    }

    override suspend fun signOut(token: RefreshToken): Boolean {
        signedOut += token.cookie
        return onSignOut()
    }
}
