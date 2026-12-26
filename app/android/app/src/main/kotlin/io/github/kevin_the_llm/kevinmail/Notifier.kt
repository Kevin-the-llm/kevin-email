package io.github.kevin_the_llm.kevinmail

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput

/**
 * New mail, as Android notifications. Dart decides what to show
 * (lib/platform/mail_watch.dart); this only shows it. On the lock screen
 * only "New mail" shows: the sender, subject and picture wait for the unlock.
 */
class Notifier(private val context: Context) {
    private val manager = NotificationManagerCompat.from(context)

    init {
        if (Build.VERSION.SDK_INT >= 26) {
            val m = context.getSystemService(NotificationManager::class.java)
            m.createNotificationChannel(NotificationChannel(
                CHANNEL, "New mail", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "New mail in your Inbox."
                lockscreenVisibility = Notification.VISIBILITY_PRIVATE
            })
        }
    }

    /**
     * Shows (or replaces) [thread]'s notification, with a button for each of
     * [actions] ("archive", "read", "reply"). A [quiet] one makes no sound.
     */
    fun show(
        thread: String, title: String, text: String, logo: ByteArray?, letter: String?,
        actions: List<String>, quiet: Boolean,
    ) {
        if (!manager.areNotificationsEnabled()) return
        val open = PendingIntent.getActivity(context, idOf(thread),
            Intent(context, MainActivity::class.java)
                .putExtra(EXTRA_THREAD, thread)
                .putExtra(EXTRA_KEY, tapKey(context))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val onLock = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_mail)
            .setContentTitle("New mail")
            .build()
        val builder = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_mail)
            .setContentTitle(title)
            .setContentText(text)
            .setCategory(NotificationCompat.CATEGORY_EMAIL)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(onLock)
            .setAutoCancel(true)
            .setContentIntent(open)
            .setSilent(quiet)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
        for (action in actions) {
            val button = buttonFor(thread, action)
            if (button != null) builder.addAction(button)
        }
        val picture = pictureOf(logo, letter)
        if (picture != null) builder.setLargeIcon(picture)
        try {
            manager.notify(idOf(thread), builder.build())
        } catch (e: SecurityException) {
            // The person took the permission away since the check above.
        }
    }

    fun cancel(thread: String) = manager.cancel(idOf(thread))

    fun cancelAll() = manager.cancelAll()

    /**
     * One of Gmail's buttons. Each works only on an unlocked phone, so
     * nobody can archive or reply from the lock screen. Only Reply asks
     * Android for the unlock: that ask also closes the whole shade, so
     * Archive and Mark as read check the lock in [NotificationActions].
     */
    private fun buttonFor(thread: String, action: String): NotificationCompat.Action? {
        val icon: Int
        val label: String
        val semantic: Int
        when (action) {
            NotificationActions.ARCHIVE -> {
                icon = R.drawable.ic_action_archive
                label = "Archive"
                semantic = NotificationCompat.Action.SEMANTIC_ACTION_ARCHIVE
            }
            NotificationActions.READ -> {
                icon = R.drawable.ic_action_read
                label = "Mark as read"
                semantic = NotificationCompat.Action.SEMANTIC_ACTION_MARK_AS_READ
            }
            NotificationActions.REPLY -> {
                icon = R.drawable.ic_action_reply
                label = "Reply"
                semantic = NotificationCompat.Action.SEMANTIC_ACTION_REPLY
            }
            else -> return null
        }
        val builder = NotificationCompat.Action.Builder(icon, label, NotificationActions.pressFor(context, thread, action))
            .setSemanticAction(semantic)
            .setShowsUserInterface(false)
        if (action == NotificationActions.REPLY) {
            builder.setAuthenticationRequired(true)
            builder.addRemoteInput(RemoteInput.Builder(NotificationActions.REPLY_TEXT)
                .setLabel("Reply")
                .build())
            // No made-up replies from Android: the person writes every word.
            builder.setAllowGeneratedReplies(false)
        }
        return builder.build()
    }

    /** The sender's logo when home sent one, else their letter, as a circle. */
    private fun pictureOf(logo: ByteArray?, letter: String?): Bitmap? {
        val logoBitmap = logo?.let { Pictures.decodeLogo(it) }
        if (logoBitmap != null) return Pictures.circle(logoBitmap)
        if (letter != null) return Pictures.letter(letter)
        return null
    }

    companion object {
        // The old id, so the person's sound and vibration choices stay.
        const val CHANNEL = "needs-you"
        const val EXTRA_THREAD = "io.github.kevin_the_llm.kevinmail.THREAD"
        const val EXTRA_KEY = "io.github.kevin_the_llm.kevinmail.KEY"

        /** The notification id of [thread], also the request code of its buttons. */
        fun idOf(thread: String) = 10_000 + (thread.hashCode() and 0x3fffffff)

        /**
         * A random key kept in the app's private storage and put in each
         * notification's intent. The screen is open to other apps (it is
         * the launcher's), so a thread is opened only for an intent that
         * carries this key: another app can't make the app open a thread.
         */
        @Synchronized
        fun tapKey(context: Context): String {
            val prefs = context.applicationContext.getSharedPreferences("taps", Context.MODE_PRIVATE)
            prefs.getString("key", null)?.let { return it }
            val bytes = ByteArray(24).also { java.security.SecureRandom().nextBytes(it) }
            val key = android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP)
            prefs.edit().putString("key", key).commit()
            return key
        }

        /** True only for an intent made by [show]. */
        fun fromUs(context: Context, intent: Intent): Boolean {
            val given = intent.getStringExtra(EXTRA_KEY) ?: return false
            return java.security.MessageDigest.isEqual(
                given.toByteArray(), tapKey(context).toByteArray())
        }
    }
}
