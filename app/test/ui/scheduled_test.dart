// Sending at a chosen time, and the list of mail that waits for it.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/ui/later.dart';
import 'package:kevinmail/ui/widgets.dart';

import 'helpers.dart';

Future<void> tapText(WidgetTester tester, String words) async {
  await tester.tap(find.text(words));
  await tester.pumpAndSettle();
}

Future<void> writeAndSchedule(WidgetTester tester, String choice) async {
  await tapText(tester, 'Compose');
  await tester.enterText(find.byKey(const ValueKey('To input')), 'pat@example.com');
  await tester.enterText(find.widgetWithText(TextField, 'Write your message'), 'Happy new year');
  await tester.tap(find.byTooltip('Schedule send'));
  await tester.pumpAndSettle();
  await tapText(tester, choice);
}

Future<void> openScheduled(WidgetTester tester, Size size) async {
  if (size == phone) {
    await tester.tap(find.byTooltip('Open menu'));
    await tester.pumpAndSettle();
  }
  await tapText(tester, 'Scheduled');
}

void main() {
  for (final size in [phone, desktop]) {
    testWidgets('an email waits for its time, and gets another one, $size', (tester) async {
      final api = await pumpApp(tester, size: size);
      await writeAndSchedule(tester, 'Tomorrow morning');
      expect(find.text('Goes out tomorrow at 8:00 AM'), findsOneWidget);
      expect(api.sent, isEmpty);
      final tomorrow = mailNow().toLocal().add(const Duration(days: 1));
      final waiting = api.outboxMail.single;
      expect(waiting.sendAt.toLocal(), DateTime(tomorrow.year, tomorrow.month, tomorrow.day, 8));

      ScaffoldMessenger.of(tester.element(find.byType(Scaffold).first)).clearSnackBars();
      await tester.pumpAndSettle();
      await openScheduled(tester, size);
      expect(find.text('Goes out tomorrow at 8:00 AM'), findsOneWidget);
      await tapText(tester, 'Change time');
      await tapText(tester, 'Tomorrow afternoon');
      expect(find.text('Goes out tomorrow at 1:00 PM'), findsWidgets);
      await tapText(tester, 'Send now');
      expect(api.outboxCalls, ['now/${waiting.id}']);
      expect(find.text('Nothing is scheduled.'), findsOneWidget);
    });
  }

  testWidgets('Undo and Edit both bring it back to Compose', (tester) async {
    final api = await pumpApp(tester);
    await writeAndSchedule(tester, 'Tomorrow morning');
    await tapText(tester, 'Undo');
    expect(find.text('Happy new year'), findsOneWidget);
    expect(api.outboxMail, isEmpty);

    await tester.tap(find.byTooltip('Schedule send'));
    await tester.pumpAndSettle();
    await tapText(tester, 'Tomorrow morning');
    await openScheduled(tester, phone);
    await tapText(tester, 'Edit');
    expect(find.text('Happy new year'), findsOneWidget);
    expect(api.outboxMail, isEmpty);
  });

  testWidgets('a date and time of their own', (tester) async {
    final api = await pumpApp(tester);
    await writeAndSchedule(tester, 'Pick date and time');
    await tapText(tester, '20');
    await tapText(tester, 'OK');
    await tapText(tester, 'OK');
    expect(api.outboxMail.single.sendAt.toLocal(), DateTime(2026, 12, 20, 8));
  });

  testWidgets('an older home server keeps the email in Compose', (tester) async {
    final api = FakeMailApi()..hasOutbox = false;
    await pumpApp(tester, api: api);
    await writeAndSchedule(tester, 'Tomorrow morning');
    expect(find.textContaining('needs an update'), findsOneWidget);
    expect(find.text('Happy new year'), findsOneWidget);
    expect(api.sent, isEmpty);
  });

  test('Monday is only offered when it is not tomorrow', () {
    List<String> names(DateTime now) => [for (final choice in sendChoices(now)) choice.name];
    expect(names(DateTime(2026, 12, 5, 12)), contains('Monday morning')); // a Saturday
    expect(names(DateTime(2026, 12, 6, 12)), isNot(contains('Monday morning')));
    final monday = sendChoices(DateTime(2026, 12, 7, 12)).last;
    expect(monday.time, DateTime(2026, 12, 14, 8));
  });

  test('a time to come in words', () {
    mailNow = () => DateTime(2026, 12, 5, 17);
    expect(laterTime(DateTime(2026, 12, 5, 18)), 'today at 6:00 PM');
    expect(laterTime(DateTime(2026, 12, 6, 8)), 'tomorrow at 8:00 AM');
    expect(laterTime(DateTime(2026, 12, 14, 8)), 'Mon, Dec 14 at 8:00 AM');
    expect(laterTime(DateTime(2027, 1, 4, 8)), 'Mon, Jan 4, 2027 at 8:00 AM');
  });
}
