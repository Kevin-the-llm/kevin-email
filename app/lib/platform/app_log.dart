// The app's own log, kept in memory for "Send debugging data".
//
// House rule: no mail words, addresses or subjects in logs. Lines are
// written by this app's code (event names and numbers), and every line is
// also cleaned on the way in: emails, web addresses and long numbers
// become placeholders, in case one slips into an error's text.
class AppLog {
  AppLog._();
  static final instance = AppLog._();

  static const keep = 400;
  final _lines = <String>[];

  static final _email = RegExp(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+');
  static final _url = RegExp(r'\b(?:https?|wss?|content|file)://\S+', caseSensitive: false);
  static final _number = RegExp(r'\+?\d[\d\s().-]{5,}\d');
  static final _bearer = RegExp(r'bearer\s+\S+', caseSensitive: false);
  // A JWT ("eyJ..."), or any long unbroken run of key-like letters: a
  // token, a cookie value or a key that slipped into an error's words.
  static final _token = RegExp(r'\beyJ[\w-]*\.[\w-]*\.?[\w-]*|[A-Za-z0-9_\-+/=]{32,}');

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

  void add(String event, [Map<String, Object?> facts = const {}]) {
    final f = facts.entries.map((e) => '${e.key}=${e.value}').join(' ');
    // The time goes on after cleaning: its digits are not a phone number.
    _lines.add('${DateTime.now().toUtc().toIso8601String()} ${clean('$event $f'.trim())}');
    if (_lines.length > keep) _lines.removeRange(0, _lines.length - keep);
  }

  List<String> get lines => List.unmodifiable(_lines);
}

void logEvent(String event, [Map<String, Object?> facts = const {}]) =>
    AppLog.instance.add(event, facts);
