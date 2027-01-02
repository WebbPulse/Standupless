package dev.standupless.core.session

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

private const val PROVIDER: String = "AndroidKeyStore"
private const val ALIAS: String = "session"
private const val KEY_BITS: Int = 256

/** Where the key that encrypts the stored session lives. */
internal interface SessionKeys {
    /**
     * Finds the key.
     *
     * @return the key, or `null` when it was never made or is lost.
     */
    fun find(): SecretKey?

    /**
     * Makes a new key in place of any earlier one.
     *
     * @return the key.
     */
    fun create(): SecretKey
}

/** Keeps the key in the Android Keystore, which never lets it out. */
internal class AndroidSessionKeys : SessionKeys {
    override fun find(): SecretKey? {
        val store = KeyStore.getInstance(PROVIDER)
        store.load(null)
        return store.getKey(ALIAS, null) as SecretKey?
    }

    override fun create(): SecretKey {
        val purposes = KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        val spec =
            KeyGenParameterSpec.Builder(ALIAS, purposes)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(KEY_BITS)
                .build()
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
        generator.init(spec)
        return generator.generateKey()
    }
}
