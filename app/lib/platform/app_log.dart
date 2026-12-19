// The app's own log, for "Send debug logs". On Android it is also kept in
// the sealed box, so the lines before a crash are still there next start.
//
// House rule: no mail words, addresses or subjects in logs. Lines are
// written by this app's code (event names and numbers), and every line is
// also cleaned on the way in: emails, web addresses and long numbers
// become placeholders, in case one slips into an error's text.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import '../data/secret_store.dart';

class AppLog {
  AppLog._();
  static final instance = AppLog._();

  /// A log of its own, for tests that keep it in a box.
  @visibleForTesting
  factory AppLog.forTest() => AppLog._();

  static const keep = 1000;

  /// The box file the log is kept in.
  static const boxName = 'app-log';

  /// How long after a new line the log is written to the box. Lines come
  /// in bursts, so they are saved together.
  static const saveDelay = Duration(seconds: 3);

  final _lines = <String>[];
  SealedBox? _box;
  Timer? _saveTimer;

  /// True when the app crashed since the person last answered "Send a
  /// crash report?".
  bool crashPending = false;

  static final _email = RegExp(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+');
  static final _url = RegExp(r'\b(?:https?|wss?|content|file)://\S+', caseSensitive: false);
  static final _number = RegExp(r'\+?\d[\d\s().-]{5,}\d');
  static final _bearer = RegExp(r'bearer\s+\S+', caseSensitive: false);
  // A JWT ("eyJ..."), or any long unbroken run of key-like letters: a
  // token, a cookie value or a key that slipped into an error's words.
  static final _token = RegExp(r'\beyJ[\w-]*\.[\w-]*\.?[\w-]*|[A-Za-z0-9_\-+/=]{32,}');
  static final _jwt = RegExp(r'\beyJ[\w-]*\.[\w-]*\.?[\w-]*');

  /// [line] with nothing that could name a person or carry a secret, cut to
  /// 200 letters.
  static String clean(String line) {
    var s = line
        .replaceAll(_bearer, 'Bearer [token]')
        .replaceAll(_token, '[token]')
        .replaceAll(_url, '[link]')
        .replaceAll(_email, '[email]')
        .replaceAllMapped(_number,
            (m) => m[0]!.replaceAll(RegExp(r'\D'), '').length >= 7 ? '[number]' : m[0]!);
    if (s.length > 200) s = '${s.substring(0, 200)}…';
    return s;
  }

  /// A line of a stack trace, cleaned like [clean] except for long runs of
  /// letters: a code path like kevinmail/platform/notification_actions is
  /// one, and it is what a crash report needs.
  static String cleanCode(String line) {
    var s = line
        .replaceAll(_bearer, 'Bearer [token]')
        .replaceAll(_jwt, '[token]')
        .replaceAll(_url, '[link]')
        .replaceAll(_email, '[email]');
    if (s.length > 200) s = '${s.substring(0, 200)}…';
    return s;
  }

  void add(String event, [Map<String, Object?> facts = const {}]) {
    final f = facts.entries.map((e) => '${e.key}=${e.value}').join(' ');
    // The time goes on after cleaning: its digits are not a phone number.
    _keepLine('${_now()} ${clean('$event $f'.trim())}');
  }

  /// Adds the lines of a stack trace, each cleaned with [cleanCode].
  void addCode(Iterable<String> codeLines) {
    final time = _now();
    for (final codeLine in codeLines) {
      _keepLine('$time   ${cleanCode(codeLine)}');
    }
  }

  List<String> get lines => List.unmodifiable(_lines);

  /// Keeps the log in [box] from now on, after the lines it held from the
  /// last run.
  Future<void> keepIn(SealedBox box) async {
    final earlier = await _read(box);
    _box = box;
    if (earlier == null) return;
    crashPending = crashPending || earlier.crashPending;
    final thisRun = List.of(_lines);
    _lines
      ..clear()
      ..addAll(earlier.lines)
      ..add('${_now()} --- app started again ---')
      ..addAll(thisRun);
    _trim();
    _scheduleSave();
  }

  /// Notes a crash, and saves the log at once: the app may be about to close.
  Future<void> markCrash() async {
    crashPending = true;
    await saveNow();
  }

  /// The person answered "Send a crash report?", so it isn't asked again.
  Future<void> crashAnswered() async {
    crashPending = false;
    await saveNow();
  }

  /// Writes the log to its box now, if it has one.
  Future<void> saveNow() async {
    _saveTimer?.cancel();
    _saveTimer = null;
    final box = _box;
    if (box == null) return;
    final saved = {'crash_pending': crashPending, 'lines': _lines};
    try {
      await box.put(boxName, Uint8List.fromList(utf8.encode(jsonEncode(saved))));
    } catch (_) {
      // The log is a help for debugging, never a reason to fail.
    }
  }

  void _keepLine(String line) {
    _lines.add(line);
    _trim();
    _scheduleSave();
  }

  void _trim() {
    if (_lines.length > keep) _lines.removeRange(0, _lines.length - keep);
  }

  void _scheduleSave() {
    if (_box == null || _saveTimer != null) return;
    _saveTimer = Timer(saveDelay, saveNow);
  }

  static String _now() => DateTime.now().toUtc().toIso8601String();

  /// The log kept in [box] by the last run, or null if there is none or it
  /// can't be read.
  static Future<_SavedLog?> _read(SealedBox box) async {
    try {
      final bytes = await box.get(boxName);
      if (bytes == null) return null;
      final saved = jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>;
      final lines = (saved['lines'] as List).cast<String>();
      return _SavedLog(lines, saved['crash_pending'] == true);
    } catch (_) {
      return null;
    }
  }
}

class _SavedLog {
  const _SavedLog(this.lines, this.crashPending);
  final List<String> lines;
  final bool crashPending;
}

void logEvent(String event, [Map<String, Object?> facts = const {}]) =>
    AppLog.instance.add(event, facts);
