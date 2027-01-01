package io.github.kevin_the_llm.kevinmail

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.util.Log
import android.widget.Toast

/**
 * Where Android's share sheet sends what the person shares. It has no screen:
 * it hands the item to MainActivity in the app's own task. Sharing straight to
 * MainActivity would open a second one on the one Flutter engine, and the
 * first would stay blank.
 */
class ShareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val item = SharedItem.from(intent, packageName)
        if (item != null) passOn(item)
        // Theme.NoDisplay must finish before it would show.
        finish()
    }

    private fun passOn(item: SharedItem) {
        if (item.leftOutFiles) say("Some files can't be attached.")
        val screen = item.toIntent(this).addFlags(
            Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        try {
            startActivity(screen)
        } catch (e: SecurityException) {
            // The other app named a file without the right to read it.
            Log.w("KevinMail", "a shared file came without permission")
            say("Kevin Email is not allowed to read that file.")
        }
    }

    private fun say(words: String) = Toast.makeText(applicationContext, words, Toast.LENGTH_LONG).show()
}
