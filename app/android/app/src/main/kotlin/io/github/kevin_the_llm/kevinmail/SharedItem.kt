package io.github.kevin_the_llm.kevinmail

import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.BadParcelableException
import androidx.core.content.IntentCompat

/** What another app shared: words for a new email, files to attach, or both. */
class SharedItem(
    val subject: String,
    val text: String,
    val to: List<String>,
    val cc: List<String>,
    val files: List<Uri>,
    /** True when a file was left out because this app must not read it. */
    val leftOutFiles: Boolean,
) {
    /** Passes this on to the app's screen, with the right to read the files. */
    fun toIntent(context: Context): Intent {
        val intent = Intent(Intent.ACTION_SEND_MULTIPLE).setClass(context, MainActivity::class.java)
            .putExtra(Intent.EXTRA_SUBJECT, subject)
            .putExtra(Intent.EXTRA_TEXT, text)
            .putExtra(Intent.EXTRA_EMAIL, to.toTypedArray())
            .putExtra(Intent.EXTRA_CC, cc.toTypedArray())
            .putParcelableArrayListExtra(Intent.EXTRA_STREAM, ArrayList(files))
        if (files.isEmpty()) return intent
        // Android gives the right to read only for files in the ClipData.
        val clip = ClipData.newRawUri(null, files.first())
        for (file in files.drop(1)) clip.addItem(ClipData.Item(file))
        intent.clipData = clip
        return intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    companion object {
        /** The most files the mail service takes in one email. */
        private const val MAX_FILES = 50

        /** What [intent] shares, or null when it is not a share. */
        fun from(intent: Intent, ownPackage: String): SharedItem? {
            if (intent.action != Intent.ACTION_SEND && intent.action != Intent.ACTION_SEND_MULTIPLE) return null
            return try {
                read(intent, ownPackage)
            } catch (e: BadParcelableException) {
                // Another app can put anything in there.
                null
            }
        }

        private fun read(intent: Intent, ownPackage: String): SharedItem {
            val given = filesIn(intent)
            val files = given.filter { mayRead(it, ownPackage) }.take(MAX_FILES)
            return SharedItem(
                subject = intent.getCharSequenceExtra(Intent.EXTRA_SUBJECT)?.toString() ?: "",
                text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString() ?: "",
                to = intent.getStringArrayExtra(Intent.EXTRA_EMAIL)?.filterNotNull() ?: emptyList(),
                cc = intent.getStringArrayExtra(Intent.EXTRA_CC)?.filterNotNull() ?: emptyList(),
                files = files,
                leftOutFiles = files.size < given.size,
            )
        }

        private fun filesIn(intent: Intent): List<Uri> {
            if (intent.action == Intent.ACTION_SEND) {
                val file = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
                return listOfNotNull(file)
            }
            val files = IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
            return files?.filterNotNull() ?: emptyList()
        }

        /**
         * False for a path, and for this app's own data: another app could name
         * a private file to get it mailed. Mail attachments this app opened in
         * a viewer may come back.
         */
        private fun mayRead(file: Uri, ownPackage: String): Boolean {
            if (file.scheme != "content") return false
            // "10@name" is the same place for another user of the phone.
            val authority = file.authority?.substringAfterLast('@') ?: return false
            if (authority == "$ownPackage.attachments") return true
            return authority != ownPackage && !authority.startsWith("$ownPackage.")
        }
    }
}
