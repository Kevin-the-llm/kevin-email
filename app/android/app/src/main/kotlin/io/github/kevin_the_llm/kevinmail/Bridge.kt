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
import android.provider.DocumentsContract
import android.provider.Settings
import android.util.Log
import android.widget.Toast
import androidx.core.app.NotificationManagerCompat
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/** The line between Dart (lib/platform/) and Android. */
class Bridge(private val context: Context, messenger: BinaryMessenger) :
    MethodChannel.MethodCallHandler {

    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    /** For shared files: a slow cloud file must not hold up the vault. */
    private val sharedIo = Executors.newSingleThreadExecutor()
    private val channel = MethodChannel(messenger, "io.github.kevin_the_llm.kevinmail/platform")
    private val vault = Vault(context)
    private val notifier = Notifier(context)
    private val attachmentFiles = AttachmentFiles(context)
    private val phoneContacts = PhoneContacts(context)
    private val sharedFiles = SharedFiles(context)
    val filePicker = FilePicker()
    val googleSignIn = GoogleSignIn(context)

    /** The screen, while it is open. Needed only to ask for permission. */
    var activity: Activity? = null

    /** A thread opened from a notification that Dart has not taken yet. */
    private var pendingThread: String? = null

    /** What another app shared, until Dart takes it. */
    private var pendingShare: SharedItem? = null
    private var pendingAsk: MethodChannel.Result? = null
    private var pendingContacts: MethodChannel.Result? = null

    /** Button presses that came before Dart could carry them out. */
    private class WaitingAction(val arguments: Map<String, Any?>, val done: () -> Unit) {
        var dropped = false
    }
    private val waitingActions = mutableListOf<WaitingAction>()

    /** A file waiting for the person to choose where it is saved. */
    private class PendingSave(val bytes: ByteArray, val result: MethodChannel.Result)
    private var pendingSave: PendingSave? = null

    init {
        channel.setMethodCallHandler(this)
        io.execute { attachmentFiles.deleteOld() }
    }

    /** Run [job] off the main thread; vault work touches the disk. */
    private fun off(result: MethodChannel.Result, executor: ExecutorService = io, job: () -> Any?) {
        executor.execute {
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
            "boxClear" -> off(result) { vault.boxClear(); attachmentFiles.deleteAll(); null }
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
            "cancelAllNotify" -> { notifier.cancelAll(); result.success(null) }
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
            "takeShare" -> takeShare(result)
            "pickFiles" -> pickFiles(result)
            "readShared" -> off(result, sharedIo) {
                sharedFiles.read(Uri.parse(call.argument<String>("uri")!!), call.argument<Int>("maxBytes")!!)
            }
            "finishShare" -> { finishShare(call.argument<String>("words") ?: ""); result.success(null) }
            "device" -> result.success(device())
            // Off the main thread: the phone's CA store reads files.
            "serverCas" -> off(result) { ServerCa.describe(context) }
            "usePhoneCas" -> off(result) {
                ServerCa.setUsesPhoneCas(context, call.argument<Boolean>("on") == true)
                ServerCa.describe(context)
            }
            "report" -> result.success(report(call.argument<String>("address") ?: ""))
            "openLink" -> result.success(openLink(call.argument<String>("address") ?: ""))
            "addToCalendar" -> result.success(addToCalendar(call.argument<String>("details") ?: ""))
            "openFile" -> openFile(call, result)
            "saveFile" -> saveFile(call, result)
            "askGoogleForCode" -> askGoogleForCode(call, result)
            "phoneContacts" -> readContacts(result)
            "takeCrashNotes" -> off(result) { CrashNotes.take(context) }
            else -> result.notImplemented()
        }
    }

    /**
     * A tap on the notification of [thread], or on a link to an email in Kevin Tasks,
     * which gives a message's id instead. It waits for takeOpenThread, which Dart calls
     * now, or once the person is signed in.
     */
    fun openThread(thread: String) {
        pendingThread = thread
        channel.invokeMethod("notificationTapped", null)
    }

    /**
     * Another app shared [item]. It waits for takeShare, which Dart calls now,
     * or once the person is signed in.
     */
    fun share(item: SharedItem) {
        pendingShare = item
        channel.invokeMethod("shareArrived", null)
    }

    private fun takeShare(result: MethodChannel.Result) {
        val item = pendingShare
        pendingShare = null
        if (item == null) {
            result.success(null)
            return
        }
        off(result, sharedIo) {
            mapOf(
                "subject" to item.subject,
                "text" to item.text,
                "to" to item.to,
                "cc" to item.cc,
                "files" to item.files.map { sharedFiles.describe(it) },
            )
        }
    }

    /** Answers the files the person picks to attach, as takeShare describes them. */
    private fun pickFiles(result: MethodChannel.Result) {
        filePicker.ask(activity) { picked ->
            off(result, sharedIo) { picked.map { sharedFiles.describe(it) } }
        }
    }

    /**
     * The shared email is done: back to the app it came from, as Gmail does.
     * [words] say what became of it, because this app's own message is hidden.
     */
    private fun finishShare(words: String) {
        activity?.moveTaskToBack(true)
        if (words.isNotEmpty()) Toast.makeText(context, words, Toast.LENGTH_LONG).show()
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
        answerContacts()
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

    /** Answers the phone's contacts, after asking for permission if that was never done. */
    private fun readContacts(result: MethodChannel.Result) {
        val screen = activity
        answerContacts()
        pendingContacts = result
        if (!phoneContacts.mayRead() && screen != null && phoneContacts.askOnce(screen)) return
        answerContacts()
    }

    /** Answers the waiting question for contacts: none when the person said no. */
    private fun answerContacts() {
        val waiting = pendingContacts ?: return
        pendingContacts = null
        off(waiting) { if (phoneContacts.mayRead()) phoneContacts.read() else emptyList() }
    }

    fun onPermissionResult(requestCode: Int) {
        if (requestCode == PhoneContacts.REQUEST) answerContacts()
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

    /**
     * Opens a link from a mail in the browser, or in the app that owns the
     * site. Web addresses only: another kind could start any app on the phone.
     */
    private fun openLink(address: String): Boolean {
        val link = Uri.parse(address)
        if (link.scheme != "https" && link.scheme != "http") return false
        val screen = activity ?: return false
        val intent = Intent(Intent.ACTION_VIEW, link).addCategory(Intent.CATEGORY_BROWSABLE)
        return try {
            screen.startActivity(intent)
            true
        } catch (e: ActivityNotFoundException) {
            false
        }
    }

    /**
     * Opens Kevin Calendar with a new event filled in. Nothing is saved until
     * the person does that there. False when the app is not on this phone.
     */
    private fun addToCalendar(details: String): Boolean {
        val screen = activity ?: return false
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse("kevincalendar:add?$details"))
            .setPackage("io.github.kevin_the_llm.kevincalendar")
        return try {
            screen.startActivity(intent)
            true
        } catch (e: ActivityNotFoundException) {
            false
        }
    }

    /** Shows a file from a mail in another app. Answers a FileOutcome name. */
    private fun openFile(call: MethodCall, result: MethodChannel.Result) {
        val name = call.argument<String>("name")!!
        val type = AttachmentFiles.typeFor(name, call.argument<String>("type")!!)
        val bytes = call.argument<ByteArray>("bytes")!!
        if (AttachmentFiles.isApp(name, type)) {
            result.success("refused")
            return
        }
        io.execute {
            val file = try {
                attachmentFiles.share(name, bytes)
            } catch (e: Exception) {
                Log.w(TAG, "sharing a file failed: " + e.javaClass.simpleName)
                null
            }
            main.post { result.success(if (file == null) "failed" else view(file, type)) }
        }
    }

    private fun view(file: Uri, type: String): String {
        val screen = activity ?: return "failed"
        val intent = Intent(Intent.ACTION_VIEW).setDataAndType(file, type)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        return try {
            screen.startActivity(intent)
            "done"
        } catch (e: ActivityNotFoundException) {
            "noApp"
        }
    }

    /** Answers a one-time code from Google, or null when the person said no. */
    private fun askGoogleForCode(call: MethodCall, result: MethodChannel.Result) {
        val screen = activity
        if (screen == null) {
            result.success(null)
            return
        }
        googleSignIn.askForCode(screen, call.argument<String>("clientId")!!, object : GoogleSignIn.Listener {
            override fun onCode(code: String?) = result.success(code)

            override fun onFailure(error: Exception) {
                val errorName = error.javaClass.simpleName
                Log.w(TAG, "Google's sign-in failed: $errorName")
                result.error("platform", errorName, null)
            }
        })
    }

    /** Asks where to save a file, with Android's own screen. */
    private fun saveFile(call: MethodCall, result: MethodChannel.Result) {
        val screen = activity
        if (screen == null) {
            result.success("failed")
            return
        }
        val name = call.argument<String>("name")!!
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE)
            .setType(AttachmentFiles.typeFor(name, call.argument<String>("type")!!))
            .putExtra(Intent.EXTRA_TITLE, AttachmentFiles.safeName(name))
        pendingSave?.result?.success("cancelled")
        pendingSave = PendingSave(call.argument<ByteArray>("bytes")!!, result)
        try {
            screen.startActivityForResult(intent, SAVE_FILE)
        } catch (e: ActivityNotFoundException) {
            pendingSave = null
            result.success("failed")
        }
    }

    /** The person chose [place] for the file, or null: they went back. */
    fun onActivityResult(requestCode: Int, place: Uri?) {
        if (requestCode != SAVE_FILE) return
        val save = pendingSave
        pendingSave = null
        if (place == null) {
            save?.result?.success("cancelled")
            return
        }
        io.execute {
            val saved = save != null && write(place, save.bytes)
            // Android has made an empty file already. Don't leave that behind.
            if (!saved) deleteDocument(place)
            main.post { save?.result?.success(if (saved) "done" else "failed") }
        }
    }

    private fun write(place: Uri, bytes: ByteArray): Boolean = try {
        context.contentResolver.openOutputStream(place, "wt")!!.use { it.write(bytes) }
        true
    } catch (e: Exception) {
        Log.w(TAG, "saving a file failed: " + e.javaClass.simpleName)
        false
    }

    private fun deleteDocument(place: Uri) {
        try {
            DocumentsContract.deleteDocument(context.contentResolver, place)
        } catch (e: Exception) {
            Log.w(TAG, "deleting an empty file failed: " + e.javaClass.simpleName)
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
        private const val SAVE_FILE = 42
    }
}
