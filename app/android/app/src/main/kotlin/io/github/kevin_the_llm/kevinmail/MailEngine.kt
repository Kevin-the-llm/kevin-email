package io.github.kevin_the_llm.kevinmail

import android.content.Context
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.embedding.engine.dart.DartExecutor

/**
 * The app's one Flutter engine. The screen and MailService both use it, so
 * Dart runs once: one login, one cache, one live connection. It starts
 * Dart's main(), which also runs with no screen (after a phone restart).
 */
object MailEngine {
    private var engine: FlutterEngine? = null

    /** The channel to Dart, made with the engine. */
    var bridge: Bridge? = null
        private set

    @Synchronized
    fun get(context: Context): FlutterEngine {
        engine?.let { return it }
        val app = context.applicationContext
        CrashNotes.install(app)
        val e = FlutterEngine(app)
        bridge = Bridge(app, e.dartExecutor.binaryMessenger)
        e.platformViewsController.registry.registerViewFactory(
            MailHtmlView.VIEW_TYPE, MailHtmlView.Factory(e.dartExecutor.binaryMessenger))
        e.dartExecutor.executeDartEntrypoint(DartExecutor.DartEntrypoint.createDefault())
        engine = e
        return e
    }
}
