package io.github.kevin_the_llm.kevinmail

import android.app.KeyguardManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.core.app.RemoteInput

/**
 * A press on a new-mail notification's button: Archive, Mark as read or
 * Reply. Dart does the work with the app's own login
 * (lib/platform/notification_actions.dart); this hands the press over.
 *
 * Android closes the app as "not responding" when a press is held for about
 * 10 s, and holds the next press until this one is let go. Home can take
 * longer than that, so the press is let go early and Dart carries on.
 *
 * The receiver is not exported and each press carries the tap key, so only
 * this app's own notifications can archive or send anything.
 */
class NotificationActions : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (!Notifier.fromUs(context, intent)) return
        val thread = intent.getStringExtra(Notifier.EXTRA_THREAD) ?: return
        val action = intent.action?.removePrefix(ACTION_PREFIX) ?: return
        val replyText = typedReply(intent)
        if (action == REPLY && replyText.isNullOrBlank()) return
        if (action != REPLY && phoneLocked(context)) {
            Log.i(TAG, "notification action ignored on a locked phone")
            return
        }

        val press = HeldPress(goAsync())
        main.postDelayed({ press.letGo() }, LET_GO_AFTER_MS)
        // Keeps the app running once the press is let go. Android allows this
        // start because the person just pressed a notification.
        MailService.startIfOn(context)

        var dropWaiting: () -> Unit = {}
        // Dart answers within its own limits (two 20 s calls and a 5 s one).
        // If it never does, say so instead of leaving a spinner.
        main.postDelayed({
            if (press.markAnswered()) {
                dropWaiting()
                Log.w(TAG, "notification action got no answer")
                Notifier(context.applicationContext).show(thread, "Kevin Email didn't answer",
                    "Open Kevin Email to check what happened.", null, null, emptyList(), true)
            }
        }, GIVE_UP_AFTER_MS)

        // Starts Dart if the app was closed; Dart then calls actionsReady.
        MailEngine.get(context.applicationContext)
        val bridge = MailEngine.bridge
        if (bridge == null) {
            press.markAnswered()
            return
        }
        dropWaiting = bridge.notificationAction(thread, action, replyText) { press.markAnswered() }
    }

    /**
     * True while the phone is locked. Archive and Mark as read don't ask
     * Android for the unlock (see Notifier.buttonFor), so they check here.
     */
    private fun phoneLocked(context: Context): Boolean {
        val keyguard = context.getSystemService(KeyguardManager::class.java) ?: return true
        return keyguard.isDeviceLocked
    }

    /** What the person typed in Reply's box, or null. */
    private fun typedReply(intent: Intent): String? {
        val results = RemoteInput.getResultsFromIntent(intent) ?: return null
        return results.getCharSequence(REPLY_TEXT)?.toString()
    }

    /** A press Android is waiting on. Only used on the main thread. */
    private class HeldPress(private val pending: BroadcastReceiver.PendingResult) {
        private var held = true
        private var answered = false

        /** Tells Android the press is over, once. The work may still be going. */
        fun letGo() {
            if (!held) return
            held = false
            pending.finish()
        }

        /** The work ended, or its time ran out. False if it had already. */
        fun markAnswered(): Boolean {
            if (answered) return false
            answered = true
            letGo()
            return true
        }
    }

    companion object {
        private const val TAG = "KevinMail"
        private const val ACTION_PREFIX = "io.github.kevin_the_llm.kevinmail.NOTIFY_"
        private const val LET_GO_AFTER_MS = 5_000L
        private const val GIVE_UP_AFTER_MS = 55_000L
        private val main = Handler(Looper.getMainLooper())

        const val ARCHIVE = "archive"
        const val READ = "read"
        const val REPLY = "reply"
        const val REPLY_TEXT = "io.github.kevin_the_llm.kevinmail.REPLY_TEXT"

        /**
         * The intent a button sends. Reply's must be mutable so Android can
         * add the typed words; it names this receiver, so no other app gets it.
         */
        fun pressFor(context: Context, thread: String, action: String): PendingIntent {
            // Android tells pending intents apart by action and data, not
            // extras: the thread in the data keeps each thread's buttons apart.
            val intent = Intent(context, NotificationActions::class.java)
                .setAction(ACTION_PREFIX + action)
                .setData(Uri.Builder().scheme("kevinmail-action").appendPath(thread).build())
                .putExtra(Notifier.EXTRA_THREAD, thread)
                .putExtra(Notifier.EXTRA_KEY, Notifier.tapKey(context))
            var flags = PendingIntent.FLAG_UPDATE_CURRENT
            if (action == REPLY) {
                flags = flags or PendingIntent.FLAG_MUTABLE
            } else {
                flags = flags or PendingIntent.FLAG_IMMUTABLE
            }
            return PendingIntent.getBroadcast(context, Notifier.idOf(thread), intent, flags)
        }
    }
}
