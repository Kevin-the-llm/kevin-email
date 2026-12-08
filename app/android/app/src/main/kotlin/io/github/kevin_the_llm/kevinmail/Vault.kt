package io.github.kevin_the_llm.kevinmail

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONObject

/**
 * Sealed storage, ported from kevin-texts' Vault.kt.
 *
 * Two parts, each with its own AES-256-GCM key made in Android's key store.
 * A key can't leave the phone, so a copy of the files is of no use anywhere
 * else, and the files are left out of every backup
 * (res/xml/data_extraction_rules.xml).
 *
 *  - secrets: one small file of names and values (Kevin's renewal key and
 *    the server address). Never the password.
 *  - box: the mail cache, one sealed file per name. clear() deletes the
 *    files AND the key, so nothing left on the flash can be opened again.
 */
class Vault(context: Context) {
    private val dir = File(context.filesDir, "vault").apply { mkdirs() }
    private val secretsFile = File(dir, "secrets")
    private val boxDir = File(context.filesDir, "mailcache")

    private fun key(alias: String): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        val maker = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        maker.init(
            KeyGenParameterSpec.Builder(alias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build())
        return maker.generateKey()
    }

    private fun dropKey(alias: String) {
        try {
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        } catch (e: Exception) {
            // No key yet: nothing to drop.
        }
    }

    private fun seal(alias: String, plain: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(AES_GCM)
        cipher.init(Cipher.ENCRYPT_MODE, key(alias)) // a fresh random IV each time
        return cipher.iv + cipher.doFinal(plain)
    }

    private fun open(alias: String, sealed: ByteArray): ByteArray? = try {
        val cipher = Cipher.getInstance(AES_GCM)
        cipher.init(Cipher.DECRYPT_MODE, key(alias), GCMParameterSpec(128, sealed, 0, IV))
        cipher.doFinal(sealed, IV, sealed.size - IV)
    } catch (e: Exception) {
        null // changed, cut short, or sealed with a key that is gone
    }

    /** Written whole, then renamed: a stop in the middle leaves the old file. */
    private fun writeWhole(file: File, bytes: ByteArray) {
        val next = File(file.parentFile, file.name + ".new")
        next.writeBytes(bytes)
        if (!next.renameTo(file)) {
            file.delete()
            next.renameTo(file)
        }
    }

    // ----- secrets -----

    @Synchronized
    private fun secrets(): JSONObject = try {
        open(SECRETS, secretsFile.readBytes())?.let { JSONObject(String(it, Charsets.UTF_8)) }
            ?: JSONObject()
    } catch (e: Exception) {
        JSONObject()
    }

    @Synchronized
    fun read(name: String): String? = secrets().optString(name).ifEmpty { null }

    @Synchronized
    fun write(name: String, value: String?) {
        val all = secrets()
        if (value == null) all.remove(name) else all.put(name, value)
        if (all.length() == 0) {
            secretsFile.delete()
            return
        }
        writeWhole(secretsFile, seal(SECRETS, all.toString().toByteArray(Charsets.UTF_8)))
    }

    // ----- box -----

    private fun boxFile(name: String): File {
        // Names come from the app's own code (lib/data/mail_cache.dart), but
        // a name is never allowed to leave the folder.
        require(NAME.matches(name)) { "bad name" }
        return File(boxDir.apply { mkdirs() }, name)
    }

    @Synchronized
    fun boxGet(name: String): ByteArray? {
        val f = boxFile(name)
        return if (f.exists()) open(BOX, f.readBytes()) else null
    }

    @Synchronized
    fun boxPut(name: String, bytes: ByteArray?) {
        val f = boxFile(name)
        if (bytes == null) f.delete() else writeWhole(f, seal(BOX, bytes))
    }

    @Synchronized
    fun boxClear() {
        boxDir.deleteRecursively()
        dropKey(BOX)
    }

    companion object {
        private const val SECRETS = "kevinmail-secrets"
        private const val BOX = "kevinmail-cache"
        private const val AES_GCM = "AES/GCM/NoPadding"
        private const val IV = 12
        private val NAME = Regex("^[A-Za-z0-9._-]{1,200}$")
    }
}
