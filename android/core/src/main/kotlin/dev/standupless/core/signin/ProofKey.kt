package dev.standupless.core.signin

import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

private const val VERIFIER_BYTES: Int = 32

/**
 * Makes the secret that only this app knows, and without which a sign-in code is useless.
 *
 * @return 43 random characters that are safe in a URL.
 */
internal fun newVerifier(): String {
    val bytes = ByteArray(VERIFIER_BYTES)
    SecureRandom().nextBytes(bytes)
    return encode(bytes)
}

/**
 * Makes the PKCE S256 challenge that the sign-in page may see.
 *
 * @param verifier the secret.
 * @return the challenge, which does not reveal the secret.
 */
internal fun challengeOf(verifier: String): String =
    encode(MessageDigest.getInstance("SHA-256").digest(verifier.encodeToByteArray()))

/**
 * Writes bytes in the alphabet that PKCE asks for.
 *
 * @param bytes the bytes.
 * @return the text, without padding.
 */
private fun encode(bytes: ByteArray): String =
    Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)
