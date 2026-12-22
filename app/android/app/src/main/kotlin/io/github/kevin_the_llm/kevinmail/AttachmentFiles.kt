package io.github.kevin_the_llm.kevinmail

import android.content.Context
import android.net.Uri
import android.webkit.MimeTypeMap
import androidx.core.content.FileProvider
import java.io.File
import java.util.UUID

/**
 * The files that came with a mail, on their way to another app. The app that
 * opens one gets to read that one file only (AndroidManifest.xml, provider).
 */
class AttachmentFiles(private val context: Context) {
    private val folder = File(context.cacheDir, "attachments")

    /** Puts a copy where another app can be allowed to read it. */
    fun share(name: String, bytes: ByteArray): Uri {
        deleteOld()
        // A folder of its own, so two files with one name don't mix.
        val place = File(folder, UUID.randomUUID().toString())
        place.mkdirs()
        val file = File(place, safeName(name))
        file.writeBytes(bytes)
        return FileProvider.getUriForFile(context, context.packageName + ".attachments", file)
    }

    /** Deletes copies older than an hour. A newer one may still be open. */
    fun deleteOld() {
        val anHourAgo = System.currentTimeMillis() - 60 * 60 * 1000
        for (place in folder.listFiles() ?: return) {
            if (place.lastModified() < anHourAgo) place.deleteRecursively()
        }
    }

    /** Deletes every copy, for when the person signs out. */
    fun deleteAll() {
        folder.deleteRecursively()
    }

    companion object {
        /** The sender chose [name], so it must not be able to name a folder. */
        fun safeName(name: String): String {
            val plain = name.map { if (it.isISOControl() || it in "/\\:*?\"<>|") '_' else it }
                .joinToString("").trim().trimStart('.').takeLast(120)
            return plain.ifEmpty { "attachment" }
        }

        /** The type to look for an app with. Many senders only say "some bytes". */
        fun typeFor(name: String, said: String): String {
            if (said != "application/octet-stream") return said
            val ending = name.substringAfterLast('.', "").lowercase()
            return MimeTypeMap.getSingleton().getMimeTypeFromExtension(ending) ?: said
        }

        /** True for an Android app. A stranger's mail must not install one. */
        fun isApp(name: String, type: String): Boolean {
            val ending = name.trim().substringAfterLast('.', "").lowercase()
            return ending in setOf("apk", "apks", "apkm", "xapk") || type == "application/vnd.android.package-archive"
        }
    }
}
