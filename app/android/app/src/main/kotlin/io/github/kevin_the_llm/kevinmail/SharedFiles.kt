package io.github.kevin_the_llm.kevinmail

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Log
import android.webkit.MimeTypeMap
import java.io.ByteArrayOutputStream
import java.io.FileNotFoundException

/** Reads the files for an email: those other apps share, and those the person picks. */
class SharedFiles(private val context: Context) {
    /** The name to show and send, and the size in bytes when the other app says it. */
    fun describe(file: Uri): Map<String, Any?> {
        var name: String? = null
        var size: Long? = null
        try {
            val columns = arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
            context.contentResolver.query(file, columns, null, null, null)?.use { row ->
                if (row.moveToFirst()) {
                    val nameColumn = row.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val sizeColumn = row.getColumnIndex(OpenableColumns.SIZE)
                    if (nameColumn >= 0) name = row.getString(nameColumn)
                    if (sizeColumn >= 0 && !row.isNull(sizeColumn)) size = row.getLong(sizeColumn)
                }
            }
        } catch (e: Exception) {
            // The other app's code runs here and can fail in any way.
            Log.w("KevinMail", "a shared file has no details: " + e.javaClass.simpleName)
        }
        return mapOf("uri" to file.toString(), "name" to fullName(file, name), "size" to size)
    }

    /** [name] with an ending, because the mail service tells the type from it. */
    private fun fullName(file: Uri, name: String?): String {
        val safeName = AttachmentFiles.safeName(name ?: file.lastPathSegment ?: "")
        if (safeName.contains('.')) return safeName
        val type = context.contentResolver.getType(file)
        val ending = MimeTypeMap.getSingleton().getExtensionFromMimeType(type) ?: return safeName
        return "$safeName.$ending"
    }

    /** Every byte of [file], or null when it has more than [maxBytes]. */
    fun read(file: Uri, maxBytes: Int): ByteArray? {
        val input = context.contentResolver.openInputStream(file) ?: throw FileNotFoundException()
        input.use {
            val bytes = ByteArrayOutputStream()
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val count = it.read(buffer)
                if (count < 0) return bytes.toByteArray()
                if (bytes.size() + count > maxBytes) return null
                bytes.write(buffer, 0, count)
            }
        }
    }
}
