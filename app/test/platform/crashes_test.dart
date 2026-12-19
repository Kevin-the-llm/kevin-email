import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/platform/app_log.dart';
import 'package:kevinmail/platform/crashes.dart';

void main() {
  test('a crash logs its kind, its cleaned message and the top of its stack', () {
    final log = AppLog.forTest();
    final stack = StackTrace.fromString([
      for (var i = 0; i < 50; i++) '#$i frame$i (package:kevinmail/ui/inbox.dart:$i:1)',
    ].join('\n'));
    recordCrash('dart', StateError('no mail for dana@example.com'), stack, log: log);

    expect(log.lines[0], contains('crash where=dart kind=StateError'));
    expect(log.lines[1], contains('crash.message'));
    expect(log.lines[1], isNot(contains('dana')));
    expect(log.lines[2], contains('#0 frame0 (package:kevinmail/ui/inbox.dart:0:1)'));
    expect(log.lines, hasLength(2 + crashStackLines));
    expect(log.crashPending, isTrue);
  });

  test('blank stack lines are skipped', () {
    expect(topOfStack('#0 a\n\n   \n#1 b\n'), ['#0 a', '#1 b']);
  });
}
