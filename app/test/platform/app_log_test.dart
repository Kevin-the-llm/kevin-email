import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/secret_store.dart';
import 'package:kevinmail/platform/app_log.dart';

void main() {
  test('log lines carry no addresses, links, numbers or tokens', () {
    final s = AppLog.clean('send failed for dana@example.com via https://mail.example.com/v1/x?y=1 '
        'call +1 (555) 123-4567 Bearer abc.def at 12:30 count 42');
    expect(s, isNot(contains('dana')));
    expect(s, isNot(contains('mail.example.com')));
    expect(s, isNot(contains('555')));
    expect(s, isNot(contains('abc.def')));
    expect(s, contains('[email]'));
    expect(s, contains('[link]'));
    expect(s, contains('[number]'));
    expect(s, contains('12:30'));
    expect(s, contains('count 42'));
  });

  test('the time stays readable; tokens go', () {
    logEvent('login.renew', {'error': 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc_DEF-123 and r=Zm9vYmFyYmF6cXV4cXV1eGZvb2JhcmJhenF1eA=='});
    final line = AppLog.instance.lines.last;
    expect(line, matches(RegExp(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z login\.renew ')));
    expect(line, isNot(contains('eyJ')));
    expect(line, isNot(contains('Zm9v')));
  });

  test('keeps the newest lines only, cut short', () {
    for (var i = 0; i < AppLog.keep + 10; i++) {
      logEvent('e', {'i': i, 'x': 'y' * 300});
    }
    expect(AppLog.instance.lines, hasLength(AppLog.keep));
    expect(AppLog.instance.lines.every((l) => l.length <= 201), isTrue);
  });

  test('stack lines keep their code paths but lose addresses', () {
    final line = AppLog.cleanCode('#3 NotificationActions.run (package:kevinmail/platform/notification_actions.dart:88:5) '
        'for dana@example.com');
    expect(line, contains('kevinmail/platform/notification_actions.dart:88:5'));
    expect(line, isNot(contains('dana')));
  });

  test('the last run\'s lines and crash come back from the box', () async {
    final box = MemorySealedBox();
    final lastRun = AppLog.forTest();
    await lastRun.keepIn(box);
    lastRun.add('before.crash');
    await lastRun.markCrash();

    final thisRun = AppLog.forTest();
    thisRun.add('app.started');
    await thisRun.keepIn(box);
    expect(thisRun.crashPending, isTrue);
    expect(thisRun.lines[0], endsWith('before.crash'));
    expect(thisRun.lines[1], endsWith('--- app started again ---'));
    expect(thisRun.lines[2], endsWith('app.started'));
  });

  test('once the crash is answered it is not asked again', () async {
    final box = MemorySealedBox();
    final log = AppLog.forTest();
    await log.keepIn(box);
    await log.markCrash();
    await log.crashAnswered();
    final saved = jsonDecode(utf8.decode((await box.get(AppLog.boxName))!)) as Map<String, dynamic>;
    expect(saved['crash_pending'], isFalse);
  });

  test('a broken box file is ignored', () async {
    final box = MemorySealedBox();
    await box.put(AppLog.boxName, utf8.encode('not json'));
    final log = AppLog.forTest();
    log.add('app.started');
    await log.keepIn(box);
    expect(log.lines, hasLength(1));
    expect(log.crashPending, isFalse);
    await log.saveNow();
  });
}
