package io.github.kevin_the_llm.kevinmail

import android.content.Context
import android.content.Intent
import android.os.Bundle
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine

/**
 * The screen. It borrows the app's one Flutter engine (MailEngine), which
 * MailService keeps running when the screen closes, so the live connection
 * and the login are never doubled.
 */
class MainActivity : FlutterActivity() {
    override fun provideFlutterEngine(context: Context): FlutterEngine = MailEngine.get(context)

    override fun shouldDestroyEngineWithHost(): Boolean = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        MailEngine.bridge?.activity = this
        // After a restore, or from the list of recent apps, the intent is the
        // old one: don't open the same thread or share again.
        val fresh = savedInstanceState == null &&
            (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) == 0
        if (fresh) openFrom(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        openFrom(intent)
    }

    override fun onDestroy() {
        MailEngine.bridge?.screenGone(this)
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<out String>, grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        MailEngine.bridge?.onPermissionResult(requestCode)
    }

    @Deprecated("FlutterActivity has no newer way")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val place = if (resultCode == RESULT_OK) data?.data else null
        MailEngine.bridge?.onActivityResult(requestCode, place)
        MailEngine.bridge?.filePicker?.onActivityResult(requestCode, if (resultCode == RESULT_OK) data else null)
        MailEngine.bridge?.googleSignIn?.onActivityResult(requestCode, data)
    }

    private fun openFrom(intent: Intent?) {
        if (intent == null) return
        val shared = SharedItem.from(intent, packageName)
        if (shared != null) {
            MailEngine.bridge?.share(shared)
            return
        }
        if (intent.action == OPEN_EMAIL) {
            val messageId = intent.data?.fragment?.removePrefix("/email/") ?: return
            // The screens tell a message from a thread by this.
            if (messageId.startsWith("m_")) MailEngine.bridge?.openThread(messageId)
            return
        }
        if (!Notifier.fromUs(this, intent)) return
        val thread = intent.getStringExtra(Notifier.EXTRA_THREAD) ?: return
        MailEngine.bridge?.openThread(thread)
    }

    companion object {
        /**
         * Kevin Tasks asks with this for an email like
         * https://mail.example.com/#/email/m_12ab. Only the signed-in person's own opens.
         */
        private const val OPEN_EMAIL = "io.github.kevin_the_llm.kevinmail.OPEN_EMAIL"
    }
}
