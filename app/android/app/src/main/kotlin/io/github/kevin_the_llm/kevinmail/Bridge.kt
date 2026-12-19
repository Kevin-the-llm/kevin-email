package io.github.kevin_the_llm.kevinmail

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import android.widget.Toast
import androidx.core.app.NotificationManagerCompat
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.Executors

/** The line between Dart (lib/platform/) and Android. */
class Bridge(private val context: Context, messenger: BinaryMessenger) :
    MethodChannel.MethodCallHandler {

    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private val channel = MethodChannel(messenger, "io.github.kevin_the_llm.kevinmail/platform")
    private val vault = Vault(context)
    private val notifier = Notifier(context)

    /** The screen, while it is open. Needed only to ask for permission. */
    var activity: Activity? = null

    /** A thread opened from a notification that Dart has not taken yet. */
    private var pendingThread: String? = null
    private var pendingAsk: MethodChannel.Result? = null

    /** Button presses that came before Dart could carry them out. */
    private class WaitingAction(val arguments: Map<String, Any?>, val done: () -> Unit) {
        var dropped = false
    }
    private val waitingActions = mutableListOf<WaitingAction>()

    init {
        channel.setMethodCallHandler(this)
    }

    /** Run [job] off the main thread; vault work touches the disk. */
    private fun off(result: MethodChannel.Result, job: () -> Any?) {
        io.execute {
            try {
                val value = job()
                main.post { result.success(value) }
            } catch (e: Exception) {
                // The class name only: an exception's words could hold data.
                Log.w(TAG, "job failed: " + e.javaClass.simpleName)
                main.post { result.error("platform", e.javaClass.simpleName, null) }
            }
        }
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "secretRead" -> off(result) { vault.read(call.argument<String>("key")!!) }
            "secretWrite" -> off(result) {
                vault.write(call.argument<String>("key")!!, call.argument<String>("value")); null
            }
            "boxGet" -> off(result) { vault.boxGet(call.argument<String>("name")!!) }
            "boxPut" -> off(result) {
                vault.boxPut(call.argument<String>("name")!!, call.argument<ByteArray>("bytes")); null
            }
            "boxClear" -> off(result) { vault.boxClear(); null }
            "notify" -> {
                notifier.show(call.argument<String>("thread")!!,
                    call.argument<String>("title") ?: "", call.argument<String>("text") ?: "",
                    call.argument<ByteArray>("logo"), call.argument<String>("letter"),
                    call.argument<List<String>>("actions") ?: emptyList(),
                    call.argument<Boolean>("quiet") == true)
                result.success(null)
            }
            "notificationActionsReady" -> { sendWaitingActions(); result.success(null) }
            "cancelNotify" -> {
                notifier.cancel(call.argument<String>("thread")!!)
                result.success(null)
            }
            "askNotify" -> askNotify(result)
            // Only while the screen is open: Android 12+ refuses to start a
            // foreground service from the background (after a restart the
            // boot receiver starts it, which Android allows).
            "backgroundOn" -> {
                if (activity != null) MailService.start(context) else MailService.remember(context)
                result.success(null)
            }
            "backgroundOff" -> { MailService.stop(context); result.success(null) }
            "takeOpenThread" -> { result.success(pendingThread); pendingThread = null }
            "device" -> result.success(device())
            // Off the main thread: the phone's CA store reads files.
            "serverCas" -> off(result) { ServerCa.describe(context) }
            "usePhoneCas" -> off(result) {
                ServerCa.setUsesPhoneCas(context, call.argument<Boolean>("on") == true)
                ServerCa.describe(context)
            }
            "report" -> result.success(report(call.argument<String>("address") ?: ""))
            "takeCrashNotes" -> off(result) { CrashNotes.take(context) }
            else -> result.notImplemented()
        }
    }

    /**
     * A tap on a notification: tell Dart. It is kept for takeOpenThread only
     * until Dart says the screens have it, so a tap opens its thread once.
     */
    fun openThread(thread: String) {
        pendingThread = thread
        channel.invokeMethod("openThread", thread, object : MethodChannel.Result {
            override fun success(result: Any?) {
                if (result == true && pendingThread == thread) pendingThread = null
            }
            override fun error(code: String, message: String?, details: Any?) {}
            override fun notImplemented() {}
        })
    }

    /**
     * A press on a notification's button, for Dart to carry out. [done] runs
     * once Dart has. While Dart is still starting, the press waits for
     * notificationActionsReady. Returns a call that drops a press still
     * waiting, so one the person was told failed never runs hours later.
     */
    fun notificationAction(thread: String, action: String, replyText: String?, done: () -> Unit): () -> Unit {
        val press = WaitingAction(mapOf("thread" to thread, "action" to action, "text" to replyText), done)
        send(press)
        return {
            press.dropped = true
            waitingActions.remove(press)
        }
    }

    private fun send(press: WaitingAction) {
        channel.invokeMethod("notificationAction", press.arguments, object : MethodChannel.Result {
            override fun success(result: Any?) {
                if (result == true) press.done() else keepWaiting(press)
            }
            override fun error(code: String, message: String?, details: Any?) {
                Log.w(TAG, "notification action failed in Dart")
                press.done()
            }
            override fun notImplemented() { keepWaiting(press) }
        })
    }

    /** Keep [press] for notificationActionsReady, unless it was dropped. */
    private fun keepWaiting(press: WaitingAction) {
        if (!press.dropped) waitingActions.add(press)
    }

    private fun sendWaitingActions() {
        val presses = waitingActions.toList()
        waitingActions.clear()
        for (press in presses) send(press)
    }

    /** The screen is going away: a permission question can't be answered. */
    fun screenGone(screen: Activity) {
        if (activity !== screen) return
        activity = null
        pendingAsk?.success(allowed())
        pendingAsk = null
    }

    private fun allowed(): Boolean = NotificationManagerCompat.from(context).areNotificationsEnabled()

    private fun askNotify(result: MethodChannel.Result) {
        val a = activity
        if (allowed() || Build.VERSION.SDK_INT < 33 || a == null) {
            if (allowed()) askBatteryOnce()
            result.success(allowed())
            return
        }
        if (a.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED) {
            askBatteryOnce()
            result.success(true)
            return
        }
        pendingAsk?.success(false)
        pendingAsk = result
        a.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), ASK_NOTIFY)
    }

    fun onPermissionResult(requestCode: Int) {
        if (requestCode != ASK_NOTIFY) return
        if (allowed()) askBatteryOnce()
        pendingAsk?.success(allowed())
        pendingAsk = null
    }

    /**
     * Once, opens Android's list of battery limits, with a note on what to
     * change. With limits, some phones cut the background connection and new
     * mail stops ringing. Google Play allows the direct "Ignore battery
     * optimizations?" question only for a few kinds of app, so not this one.
     */
    private fun askBatteryOnce() {
        val screen = activity ?: return
        val power = context.getSystemService(Context.POWER_SERVICE) as PowerManager
        if (power.isIgnoringBatteryOptimizations(context.packageName)) return
        val asked = context.getSharedPreferences("asked", Context.MODE_PRIVATE)
        if (asked.getBoolean("battery", false)) return
        asked.edit().putBoolean("battery", true).apply()
        try {
            screen.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            Toast.makeText(screen,
                "So new mail always rings: find Kevin Email and turn off battery optimization.",
                Toast.LENGTH_LONG).show()
        } catch (e: ActivityNotFoundException) {
            Log.w(TAG, "no battery settings screen on this phone")
        }
    }

    /**
     * Opens a "Report this answer" issue in the browser. Only this app's own
     * new-issue page, so Dart can't be used to open any other address.
     */
    private fun report(address: String): String? {
        if (!address.startsWith("https://github.com/kevin-the-llm/kevin-email/issues/new?")) return "bad"
        val screen = activity ?: return "missing"
        return try {
            screen.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(address)))
            null
        } catch (e: ActivityNotFoundException) {
            "missing"
        }
    }

    private fun device(): Map<String, Any?> {
        val power = context.getSystemService(Context.POWER_SERVICE) as PowerManager
        val info = context.packageManager.getPackageInfo(context.packageName, 0)
        return mapOf(
            "android" to Build.VERSION.SDK_INT,
            "model" to Build.MODEL,
            "app" to info.versionName,
            "notifications" to allowed(),
            "battery_saver" to power.isPowerSaveMode,
            "battery_unrestricted" to power.isIgnoringBatteryOptimizations(context.packageName),
            "background" to MailService.running,
        )
    }

    companion object {
        private const val TAG = "KevinMail"
        private const val ASK_NOTIFY = 41
    }
}
