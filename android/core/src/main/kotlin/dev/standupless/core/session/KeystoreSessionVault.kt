package dev.standupless.core.session

import android.content.Context
import android.security.keystore.KeyPermanentlyInvalidatedException
import dev.standupless.api.RefreshToken
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.GeneralSecurityException
import java.security.ProviderException
import java.util.Base64
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

private const val CIPHER: String = "AES/GCM/NoPadding"
private const val TAG_BITS: Int = 128
private const val NONCE_BYTES: Int = 12
private const val FILE_NAME: String = "session"
private val LOCK: Any = Any()

/**
 * Keeps the session in a file that only a key in the Android Keystore can open.
 *
 * The file is in the folder that Android leaves out of every backup. The key stays on the device,
 * so a copy of the file is useless anywhere else.
 *
 * @param file where the session is kept.
 * @param keys where its key lives.
 */
public class KeystoreSessionVault internal constructor(
    private val file: File,
    private val keys: SessionKeys,
) : SessionVault {
    private val draft: File = File(file.path + ".new")

    /**
     * Creates the app's vault.
     *
     * @param context any context of the app.
     */
    public constructor(context: Context) :
        this(File(context.noBackupFilesDir, FILE_NAME), AndroidSessionKeys())

    override fun load(): StoredSession? = guarded("read") {
        if (!file.exists()) return@guarded null
        val session = SealedSession.parse(file.readText())?.let(::open)
        if (session == null) delete()
        session
    }

    override fun replace(session: StoredSession) {
        guarded("save") {
            delete()
            write(session, keys.create())
        }
    }

    override fun update(session: StoredSession) {
        guarded("save") {
            if (SealedSession.parse(file.readText())?.id != session.id) {
                throw SessionStorageException("save", "it is no longer the stored one")
            }
            write(session, keys.find() ?: keys.create())
        }
    }

    override fun remove(id: String) {
        guarded("remove") {
            if (file.exists()) {
                val stored = SealedSession.parse(file.readText())
                if (stored == null || stored.id == id) delete()
            }
        }
    }

    /**
     * Decrypts a session.
     *
     * @param sealed the session as it is in the file.
     * @return the session, or `null` when its key is lost or is not the one that sealed it.
     */
    private fun open(sealed: SealedSession): StoredSession? {
        val key = keys.find() ?: return null
        val cookie =
            try {
                val cipher = Cipher.getInstance(CIPHER)
                cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(TAG_BITS, sealed.nonce))
                cipher.updateAAD(sealed.id.encodeToByteArray())
                cipher.doFinal(sealed.content).decodeToString()
            } catch (_: AEADBadTagException) {
                return null
            } catch (_: KeyPermanentlyInvalidatedException) {
                return null
            }
        return RefreshToken.parse(cookie)?.let { token -> StoredSession(sealed.id, token) }
    }

    /**
     * Encrypts a session and swaps it in, so that the file always holds a whole session.
     *
     * @param session the session.
     * @param key the key to encrypt it with.
     */
    private fun write(session: StoredSession, key: SecretKey) {
        val cipher = Cipher.getInstance(CIPHER)
        cipher.init(Cipher.ENCRYPT_MODE, key)
        cipher.updateAAD(session.id.encodeToByteArray())
        val content = cipher.doFinal(session.refreshToken.cookie.encodeToByteArray())
        val sealed = SealedSession(session.id, cipher.iv, content)
        FileOutputStream(draft).use { output ->
            output.write(sealed.toText().encodeToByteArray())
            output.fd.sync()
        }
        Files.move(draft.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE)
    }

    /** Removes the session and any unfinished copy of it. */
    private fun delete() {
        Files.deleteIfExists(file.toPath())
        Files.deleteIfExists(draft.toPath())
    }

    /**
     * Runs one change at a time, and reports its failure without what the error says.
     *
     * @param T the type of the result.
     * @param action what is being done, for the error.
     * @param block does it.
     * @return the block's result.
     * @throws SessionStorageException when it failed.
     */
    private fun <T> guarded(action: String, block: () -> T): T = synchronized(LOCK) {
        try {
            block()
        } catch (error: IOException) {
            throw SessionStorageException(action, error.javaClass.name)
        } catch (error: GeneralSecurityException) {
            throw SessionStorageException(action, error.javaClass.name)
        } catch (error: ProviderException) {
            throw SessionStorageException(action, error.javaClass.name)
        }
    }
}

/**
 * A session as it is in the file, with its token encrypted.
 *
 * @property id the session's id, which is not secret but is protected against changes.
 * @property nonce the number that the cipher used once.
 * @property content the encrypted token.
 */
private class SealedSession(val id: String, val nonce: ByteArray, val content: ByteArray) {
    private val isWhole: Boolean
        get() = nonce.size == NONCE_BYTES && content.size > TAG_BITS / Byte.SIZE_BITS

    /**
     * Writes the session as text.
     *
     * @return one line for each part.
     */
    fun toText(): String {
        val encoder = Base64.getEncoder()
        val parts = listOf(id, encoder.encodeToString(nonce), encoder.encodeToString(content))
        return parts.joinToString("\n")
    }

    /** Reads sessions. */
    companion object {
        /**
         * Reads a session from text.
         *
         * @param text the file's text.
         * @return the session, or `null` when the text is not one.
         */
        fun parse(text: String): SealedSession? {
            val parts = text.split("\n")
            if (parts.size != 3) return null
            return try {
                val decoder = Base64.getDecoder()
                val nonce = decoder.decode(parts[1])
                val content = decoder.decode(parts[2])
                SealedSession(parts[0], nonce, content).takeIf { it.isWhole }
            } catch (_: IllegalArgumentException) {
                null
            }
        }
    }
}
