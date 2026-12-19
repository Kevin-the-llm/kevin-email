package io.github.kevin_the_llm.kevinmail

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.content.Context
import android.os.Build
import java.io.File
import java.io.PrintWriter
import java.io.StringWriter

/**
 * Writes down the app's crashes so the next start can put them in the debug
 * log (lib/platform/crashes.dart). Kotlin crashes are caught as they happen;
 * native crashes and "not responding" come from Android's exit records.
 * Everything stays in the app's private files until Dart takes it.
 */
object CrashNotes {
    private const val FILE = "last-crash.txt"
    private const val PREFS = "crash-notes"
    private const val SEEN_UNTIL = "seen-until"
    private const val MAX_CHARS = 20_000
    private var installed = false

    /** Catches uncaught Kotlin exceptions, then lets Android close the app as before. */
    @Synchronized
    fun install(context: Context) {
        if (installed) return
        installed = true
        val app = context.applicationContext
        val androidHandler = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, error ->
            try {
                write(app, error)
            } catch (e: Throwable) {
                // Writing the note must never stop the crash from being handled.
            }
            androidHandler?.uncaughtException(thread, error)
        }
    }

    /**
     * What happened since the last call: the Kotlin crash, if any, and each
     * crash or "not responding" in Android's exit records. Each note's first
     * line says what it was; the rest is its stack, if it has one.
     */
    fun take(context: Context): List<String> {
        val notes = mutableListOf<String>()
        val file = File(context.filesDir, FILE)
        if (file.exists()) {
            notes.add(file.readText())
            file.delete()
        }
        notes.addAll(exitNotes(context))
        return notes
    }

    private fun write(context: Context, error: Throwable) {
        val stack = StringWriter()
        error.printStackTrace(PrintWriter(stack))
        File(context.filesDir, FILE).writeText(stack.toString().take(MAX_CHARS))
    }

    /** Exit records newer than the last ones taken. Android 11 and later keep them. */
    private fun exitNotes(context: Context): List<String> {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return emptyList()
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val activityManager = context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        val records = activityManager.getHistoricalProcessExitReasons(null, 0, 10)
        // First start with crash notes: older exits came from older versions,
        // so only mark them seen rather than ask about weeks-old crashes.
        if (!prefs.contains(SEEN_UNTIL)) {
            val newestOld = records.maxOfOrNull { it.timestamp } ?: 0L
            prefs.edit().putLong(SEEN_UNTIL, newestOld).apply()
            return emptyList()
        }
        val seenUntil = prefs.getLong(SEEN_UNTIL, 0L)
        val notes = mutableListOf<String>()
        var newest = seenUntil
        for (record in records) {
            if (record.timestamp <= seenUntil) continue
            if (record.timestamp > newest) newest = record.timestamp
            val kind = exitKind(record.reason) ?: continue
            notes.add("exit=$kind at=${record.timestamp} why=${record.description ?: "none"}")
        }
        prefs.edit().putLong(SEEN_UNTIL, newest).apply()
        return notes
    }

    /** The exits worth a crash report, by name; null for the rest. */
    private fun exitKind(reason: Int): String? = when (reason) {
        ApplicationExitInfo.REASON_CRASH -> "crash"
        ApplicationExitInfo.REASON_CRASH_NATIVE -> "native_crash"
        ApplicationExitInfo.REASON_ANR -> "not_responding"
        else -> null
    }
}
