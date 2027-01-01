package io.github.kevin_the_llm.kevinmail

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri

/** Lets the person pick files to attach, with Android's own screen. */
class FilePicker {
    private var onPicked: ((List<Uri>) -> Unit)? = null

    /** Calls [answer] once, with no files when the person goes back. */
    fun ask(screen: Activity?, answer: (List<Uri>) -> Unit) {
        finish(emptyList())
        if (screen == null) {
            answer(emptyList())
            return
        }
        onPicked = answer
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE)
            .setType("*/*")
            .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
        try {
            screen.startActivityForResult(intent, REQUEST)
        } catch (e: ActivityNotFoundException) {
            finish(emptyList())
        }
    }

    /** [data] is null when the person went back. */
    fun onActivityResult(requestCode: Int, data: Intent?) {
        if (requestCode == REQUEST) finish(filesIn(data))
    }

    private fun finish(files: List<Uri>) {
        val answer = onPicked
        onPicked = null
        answer?.invoke(files)
    }

    /** One file comes as the data, several come as the ClipData. */
    private fun filesIn(data: Intent?): List<Uri> {
        val clip = data?.clipData ?: return listOfNotNull(data?.data)
        return List(clip.itemCount) { clip.getItemAt(it).uri }
    }

    companion object {
        private const val REQUEST = 47
    }
}
