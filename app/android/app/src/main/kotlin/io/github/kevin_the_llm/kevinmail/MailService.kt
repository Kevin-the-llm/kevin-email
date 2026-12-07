package io.github.kevin_the_llm.kevinmail

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.app.Service.STOP_FOREGROUND_REMOVE
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat

/**
 * Keeps the app's Flutter engine, and with it the one live connection to
 * the mail service, running while the app is closed, so mail that needs the
 * person shows as a notification. As kevin-texts' SecureService: there is no
 * Google push, because the server stays private and never talks to Google.
 *
 * Android asks for a notification that stays while this runs. It is quiet
 * and says only that Kevin Email is on.
 */
class MailService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(NotificationChannel(
                CHANNEL, "Kevin Email is on", NotificationManager.IMPORTANCE_MIN))
        }
        val open = PendingIntent.getActivity(this, 2,
            Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n: Notification = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_mail)
            .setContentTitle("Kevin Email is on")
            .setContentText("Waiting for new mail from home.")
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setOngoing(true)
            .setShowWhen(false)
            .setContentIntent(open)
            .build()
        // startForeground comes first, every time, also for a stop: a
        // service started with startForegroundService that stops before it
        // makes Android end the whole app.
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING)
            } else {
                startForeground(ID, n)
            }
        } catch (e: RuntimeException) {
            // Android said no (a start it no longer allows). Android has
            // then already ended the foreground start, so stopping is safe.
            // Mail still comes while the app is open.
            Log.w("KevinMail", "background can't stay on: " + e.javaClass.simpleName)
            stopSelf()
            return START_NOT_STICKY
        }
        if (intent?.action == ACTION_STOP || !prefs(this).getBoolean("on", false)) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        running = true
        // Starts Dart if the screen has not; Dart's main() starts the watch.
        MailEngine.get(applicationContext)
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "mail-on"
        private const val ID = 7101
        private const val ACTION_STOP = "io.github.kevin_the_llm.kevinmail.STOP"

        @Volatile
        var running = false
            private set

        private fun prefs(context: Context) =
            context.applicationContext.getSharedPreferences("background", Context.MODE_PRIVATE)

        /** Turn on, and remember it for after a phone restart. */
        fun start(context: Context) {
            remember(context)
            startIfOn(context)
        }

        /** Remember "on" without starting now (the screen is not open). */
        fun remember(context: Context) {
            prefs(context).edit().putBoolean("on", true).commit()
        }

        fun startIfOn(context: Context) {
            val app = context.applicationContext
            if (!prefs(app).getBoolean("on", false) || running) return
            try {
                val intent = Intent(app, MailService::class.java)
                if (Build.VERSION.SDK_INT >= 26) app.startForegroundService(intent)
                else app.startService(intent)
            } catch (e: RuntimeException) {
                Log.w("KevinMail", "background not started: " + e.javaClass.simpleName)
            }
        }

        /**
         * Turn off. If a start may still be on its way, the service is told
         * to stop itself (after its startForeground), never stopped from
         * outside before it: that would end the app.
         */
        fun stop(context: Context) {
            val app = context.applicationContext
            prefs(app).edit().putBoolean("on", false).commit()
            if (!running) return // a start on its way sees "off" and stops itself
            try {
                val intent = Intent(app, MailService::class.java).setAction(ACTION_STOP)
                if (Build.VERSION.SDK_INT >= 26) app.startForegroundService(intent)
                else app.startService(intent)
            } catch (e: RuntimeException) {
                // Not allowed from the background: it is running in the
                // foreground already, so stopping it from outside is safe.
                app.stopService(Intent(app, MailService::class.java))
            }
        }
    }
}

/** The phone has started: connect again, if the person was signed in. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED) MailService.startIfOn(context)
    }
}
