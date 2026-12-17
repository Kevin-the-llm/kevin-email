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

    private fun idOf(thread: String) = 10_000 + (thread.hashCode() and 0x3fffffff)

    fun show(thread: String, title: String, text: String, logo: ByteArray?, letter: String?) {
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
        val picture = pictureOf(logo, letter)
        if (picture != null) builder.setLargeIcon(picture)
        try {
            manager.notify(idOf(thread), builder.build())
        } catch (e: SecurityException) {
            // The person took the permission away since the check above.
        }
    }

    fun cancel(thread: String) = manager.cancel(idOf(thread))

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
