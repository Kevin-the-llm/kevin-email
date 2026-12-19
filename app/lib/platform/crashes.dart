// Crashes go into the app's log (app_log.dart) with their stack trace, so
// "Send debug logs" can carry them to Kevin. Dart errors are caught here;
// Android's own crashes are written down by CrashNotes.kt and picked up at
// the next start.
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'app_log.dart';
import 'channel.dart';

/// The most stack lines kept for one crash. The top of the stack is where
/// it broke; the rest is mostly Flutter's own frames.
const crashStackLines = 30;

/// Sends uncaught Dart and Flutter errors to the log. Call once, first
/// thing in main().
void catchCrashes() {
  final flutterHandler = FlutterError.onError;
  FlutterError.onError = (details) {
    recordCrash('flutter', details.exception, details.stack);
    flutterHandler?.call(details);
  };
  PlatformDispatcher.instance.onError = (error, stack) {
    recordCrash('dart', error, stack);
    // Not handled here: Flutter still prints it as before.
    return false;
  };
}

/// Logs one crash: its kind, its message (cleaned) and the top of its stack.
void recordCrash(String where, Object error, StackTrace? stack, {AppLog? log}) {
  final appLog = log ?? AppLog.instance;
  appLog.add('crash', {'where': where, 'kind': error.runtimeType});
  appLog.add('crash.message ${error.toString()}');
  if (stack != null) {
    appLog.addCode(topOfStack(stack.toString()));
  }
  appLog.markCrash();
}

/// The first [crashStackLines] lines of [stack] that aren't blank.
List<String> topOfStack(String stack) {
  final kept = <String>[];
  for (final line in stack.split('\n')) {
    if (line.trim().isEmpty) continue;
    kept.add(line.trimRight());
    if (kept.length >= crashStackLines) break;
  }
  return kept;
}

/// Picks up what Android wrote down about crashes since the last start
/// (CrashNotes.kt) and puts it in the log.
Future<void> takeAndroidCrashNotes({AppLog? log}) async {
  if (!onAndroid) return;
  final appLog = log ?? AppLog.instance;
  List<String> notes;
  try {
    notes = await platformChannel.invokeListMethod<String>('takeCrashNotes') ?? const [];
  } on PlatformException {
    return;
  }
  if (notes.isEmpty) return;
  for (final note in notes) {
    final noteLines = note.split('\n');
    appLog.add('crash.android ${noteLines.first}');
    appLog.addCode(topOfStack(noteLines.skip(1).join('\n')));
  }
  await appLog.markCrash();
}
