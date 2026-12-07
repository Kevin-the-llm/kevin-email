// Server-sent events: a parser, and a connection that stays up.
//
// GET /v1/events sends one JSON Event per "data:" line and a comment every
// 25 seconds. The connection here:
//  * reconnects by itself, waiting longer after each failure (1 s up to
//    60 s, with jitter, so a restarted server is not hit by every phone at
//    once), and passes Last-Event-ID so missed events are replayed;
//  * treats 70 seconds of silence as a dead connection (two keepalives
//    missed), as phones on mobile data often keep a dead socket open;
//  * renews Kevin's token on a 401 once, then stops with SignInAgain.
import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'mail_api.dart' show SignInAgain;

/// One parsed event.
class SseEvent {
  const SseEvent({this.id, this.event = 'message', required this.data});
  final String? id;
  final String event;
  final String data;
}

/// Turns chunks of text into events, as the WHATWG spec says: lines end in
/// \n, \r\n or \r; a blank line ends an event; ":" starts a comment.
class SseParser {
  final _data = StringBuffer();
  var _hasData = false;
  String? _id;
  String _event = 'message';
  String _rest = '';

  /// The last id the server sent (also on an event with no data).
  String? lastId;

  /// Retry time the server asked for, if any.
  Duration? retry;

  /// The most one line or one event may hold. Events carry ids and marks
  /// only, so a bigger one is a broken or hostile stream: the connection
  /// is dropped and opened again.
  static const maxSize = 1 << 20;

  List<SseEvent> add(String chunk) {
    final out = <SseEvent>[];
    var text = _rest + chunk;
    if (text.length > maxSize) throw const FormatException('SSE line too long');
    // The last chunk ended with "\r": a "\n" now is the same line end.
    if (_skipLf && text.startsWith('\n')) text = text.substring(1);
    _skipLf = false;
    final lines = text.split(RegExp(r'\r\n|\r|\n'));
    // A chunk can end in the middle of a line, or between \r and \n.
    _rest = lines.removeLast();
    for (final line in lines) {
      _line(line, out);
    }
    if (_rest.isEmpty && text.endsWith('\r')) _skipLf = true;
    return out;
  }

  var _skipLf = false;

  void _line(String line, List<SseEvent> out) {
    if (line.isEmpty) {
      if (_hasData) {
        var d = _data.toString();
        if (d.endsWith('\n')) d = d.substring(0, d.length - 1);
        out.add(SseEvent(id: _id ?? lastId, event: _event, data: d));
      }
      _data.clear();
      _hasData = false;
      _event = 'message';
      _id = null;
      return;
    }
    if (line.startsWith(':')) return;
    final colon = line.indexOf(':');
    final field = colon < 0 ? line : line.substring(0, colon);
    var value = colon < 0 ? '' : line.substring(colon + 1);
    if (value.startsWith(' ')) value = value.substring(1);
    switch (field) {
      case 'data':
        if (_data.length + value.length > maxSize) {
          throw const FormatException('SSE event too big');
        }
        _data
          ..write(value)
          ..write('\n');
        _hasData = true;
      case 'id':
        if (!value.contains('\u0000')) _id = lastId = value;
      case 'event':
        _event = value;
      case 'retry':
        final ms = int.tryParse(value);
        if (ms != null) retry = Duration(milliseconds: ms);
    }
  }
}

/// How long to wait before try number [failures] (1, 2, 3...).
Duration backoff(
  int failures, {
  Random? random,
  Duration max = const Duration(seconds: 60),
}) {
  final base = min(
    max.inMilliseconds,
    1000 * pow(2, min(failures - 1, 10)).toInt(),
  );
  // Wait between half and all of it.
  final r = (random ?? Random()).nextDouble();
  return Duration(milliseconds: (base * (0.5 + r / 2)).round());
}

/// The state of the live connection, for Settings and debug reports.
enum LiveState { off, connecting, open, waiting, signedOut }

class LiveStats {
  LiveState state = LiveState.off;
  int connects = 0;
  int failures = 0;
  int events = 0;
  DateTime? lastEventAt;
  DateTime? openSince;

  Map<String, Object?> toJson() => {
    'state': state.name,
    'connects': connects,
    'failures': failures,
    'events': events,
    'last_event_age_s': lastEventAt == null
        ? null
        : DateTime.now().difference(lastEventAt!).inSeconds,
  };
}

/// One attempt to open the stream: gives the status and the text chunks.
typedef OpenStream =
    Future<(int, Stream<String>, Future<void> Function())> Function(
      String? lastEventId,
    );

/// Keeps a stream of [SseEvent]s up until the listener cancels.
///
/// [open] opens one connection. A 401 calls [renew] once (which may throw to
/// end the stream, for example SignInAgain); any other failure waits
/// [backoff] and tries again.
Stream<SseEvent> liveEvents({
  required OpenStream open,
  required Future<void> Function() renew,
  LiveStats? stats,
  Duration silence = const Duration(seconds: 70),
  Duration Function(int failures)? wait,
  String? lastEventId,
}) {
  final st = stats ?? LiveStats();
  final delay = wait ?? backoff;
  late StreamController<SseEvent> ctrl;
  var stopped = false;
  Future<void> Function()? closeNow;
  Completer<void>? sleeping;

  Future<void> nap(Duration d) async {
    st.state = LiveState.waiting;
    final c = sleeping = Completer<void>();
    final t = Timer(d, () {
      if (!c.isCompleted) c.complete();
    });
    await c.future;
    t.cancel();
  }

  Future<void> run() async {
    var renewed = false;
    final parser = SseParser()..lastId = lastEventId;
    while (!stopped) {
      st.state = LiveState.connecting;
      try {
        final (status, chunks, close) = await open(parser.lastId);
        closeNow = close;
        if (status == 401 && !renewed) {
          await close();
          renewed = true;
          await renew(); // throws to stop
          continue;
        }
        if (status != 200) {
          await close();
          throw StateError('status $status');
        }
        st.state = LiveState.open;
        st.connects += 1;
        st.openSince = DateTime.now();
        // A new server-side stream: the parser starts clean but keeps the id.
        final p = SseParser()..lastId = parser.lastId;
        try {
          await for (final chunk in chunks.timeout(
            silence,
            onTimeout: (sink) {
              sink.close();
            },
          )) {
            for (final e in p.add(chunk)) {
              parser.lastId = p.lastId;
              st.events += 1;
              st.lastEventAt = DateTime.now();
              st.failures = 0;
              renewed = false;
              if (!stopped) ctrl.add(e);
            }
            parser.lastId = p.lastId;
            if (p.retry != null) parser.retry = p.retry;
            if (stopped) break;
          }
        } finally {
          // Also after an error (a broken or oversized stream): leaving the
          // loop alone would keep the socket or the fetch open.
          await close();
        }
        if (stopped) break;
        // The server closed it (deploy, idle proxy). Try again soon.
        st.failures++;
      } catch (e) {
        if (stopped) break;
        if (e is SignInAgain) {
          // renew() said no: the login is gone. The app shows sign-in.
          st.state = LiveState.signedOut;
          ctrl.addError(e);
          break;
        }
        st.failures++;
      }
      if (stopped) break;
      await nap(
        parser.retry != null && st.failures <= 1
            ? parser.retry!
            : delay(max(1, st.failures)),
      );
    }
    if (st.state != LiveState.signedOut) st.state = LiveState.off;
    await ctrl.close();
  }

  ctrl = StreamController<SseEvent>(
    onListen: () => unawaited(run()),
    onCancel: () async {
      stopped = true;
      final s = sleeping;
      if (s != null && !s.isCompleted) s.complete();
      await closeNow?.call();
    },
  );
  return ctrl.stream;
}

/// Bytes to text, across chunk edges.
Stream<String> utf8Chunks(Stream<List<int>> bytes) =>
    bytes.transform(const Utf8Decoder(allowMalformed: true));
