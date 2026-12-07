import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/sse.dart';

void main() {
  group('parser', () {
    test('events, comments, ids and multi-line data', () {
      final p = SseParser();
      final out = p.add(': hi\nid: 1\nevent: x\ndata: a\ndata: b\n\ndata:c\n\n');
      expect(out.map((e) => (e.id, e.event, e.data)), [('1', 'x', 'a\nb'), ('1', 'message', 'c')]);
      expect(p.lastId, '1');
    });

    test('chunks split anywhere, also between \\r and \\n', () {
      final p = SseParser();
      const all = 'id: 9\r\ndata: {"a":1}\r\n\r\ndata: two\r\n\r\n';
      final out = <SseEvent>[];
      for (var i = 0; i < all.length; i++) {
        out.addAll(p.add(all[i]));
      }
      expect(out.map((e) => e.data), ['{"a":1}', 'two']);
      expect(p.lastId, '9');
    });

    test('a line or event over 1 MiB drops the connection', () {
      expect(() => SseParser().add('data: ${'x' * (SseParser.maxSize + 1)}'), throwsFormatException);
      final p = SseParser();
      final line = 'data: ${'x' * 1000}\n';
      expect(() {
        for (var i = 0; i < 1100; i++) {
          p.add(line);
        }
      }, throwsFormatException);
    });

    test('retry', () {
      final p = SseParser()..add('retry: 3000\n\n');
      expect(p.retry, const Duration(seconds: 3));
    });
  });

  test('backoff grows to a minute, with jitter', () {
    expect(backoff(1).inMilliseconds, inInclusiveRange(500, 1000));
    expect(backoff(4).inMilliseconds, inInclusiveRange(4000, 8000));
    expect(backoff(30).inMilliseconds, inInclusiveRange(30000, 60000));
  });

  test('reconnects with Last-Event-ID; a 401 renews once', () async {
    final asked = <String?>[];
    final streams = <StreamController<String>>[];
    var renewals = 0;
    var call = 0;
    final events = liveEvents(
      wait: (_) => Duration.zero,
      renew: () async => renewals++,
      open: (lastId) async {
        asked.add(lastId);
        call++;
        if (call == 2) return (401, const Stream<String>.empty(), () async {});
        final c = StreamController<String>();
        streams.add(c);
        return (200, c.stream, () async => c.close());
      },
    );
    final got = <String>[];
    final sub = events.listen((e) => got.add(e.data));
    await pumpEventQueue();
    streams[0].add('id: 5\ndata: one\n\n');
    await streams[0].close(); // the server went away
    await pumpEventQueue();
    streams[1].add('id: 6\ndata: two\n\n');
    await pumpEventQueue();
    expect(got, ['one', 'two']);
    expect(asked, [null, '5', '5']);
    expect(renewals, 1);
    await sub.cancel();
  });

  test('a refused renewal ends the stream with SignInAgain', () async {
    final events = liveEvents(
      wait: (_) => Duration.zero,
      renew: () async => throw const SignInAgain(),
      open: (_) async => (401, const Stream<String>.empty(), () async {}),
    );
    final stats = <Object>[];
    await events.handleError(stats.add).drain<void>();
    expect(stats.single, isA<SignInAgain>());
  });

  test('a broken stream is closed before the next try', () async {
    var closes = 0, opens = 0;
    final events = liveEvents(
      wait: (_) => const Duration(milliseconds: 1),
      renew: () async {},
      open: (_) async {
        opens++;
        final c = StreamController<String>();
        c.add('data: ${'x' * (SseParser.maxSize + 1)}');
        return (200, c.stream, () async => closes++);
      },
    );
    final sub = events.listen((_) {});
    await Future<void>.delayed(const Duration(milliseconds: 50));
    await sub.cancel();
    expect(opens, greaterThan(1));
    expect(closes, greaterThanOrEqualTo(opens - 1));
  });

  test('silence counts as a dead connection', () async {
    var opens = 0;
    final stats = LiveStats();
    final events = liveEvents(
      stats: stats,
      silence: const Duration(milliseconds: 20),
      wait: (_) => const Duration(milliseconds: 1),
      renew: () async {},
      open: (_) async {
        opens++;
        final c = StreamController<String>();
        return (200, c.stream, () async => c.close());
      },
    );
    final sub = events.listen((_) {});
    await Future<void>.delayed(const Duration(milliseconds: 120));
    await sub.cancel();
    expect(opens, greaterThan(1));
    expect(stats.connects, opens);
  });
}
