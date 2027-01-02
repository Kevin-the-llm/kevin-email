// The swipe choices in Settings, and what each one does to a row.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';

import 'helpers.dart';
import 'selecting_test.dart' show chooseFromMenu, idsIn;
import 'snooze_test.dart' show snoozedUntil, tapText;

const _right = Offset(600, 0);
const _left = Offset(-600, 0);

Future<FakeMailApi> pumpWithSwipes(WidgetTester tester, {Swipe? left, Swipe? right}) async {
  final api = FakeMailApi();
  await api.saveSettings(
    Settings(
      backgroundReading: true,
      spamLevel: 'normal',
      briefing: false,
      briefingTime: '08:00',
      theme: 'system',
      swipeLeft: left,
      swipeRight: right,
    ),
  );
  return pumpApp(tester, api: api);
}

Future<void> swipe(WidgetTester tester, String sender, Offset way) async {
  await tester.drag(find.text(sender), way);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('each way does what was chosen for it', (tester) async {
    final api = await pumpWithSwipes(tester, left: Swipe.delete, right: Swipe.readUnread);
    final wasUnread = (await idsIn(api, MailView.unread)).contains('t_water');
    await swipe(tester, 'City Water', _right);
    expect((await idsIn(api, MailView.unread)).contains('t_water'), !wasUnread);
    expect(find.text('City Water'), findsOneWidget);

    await swipe(tester, 'City Water', _left);
    expect(await idsIn(api, MailView.trash), ['t_water']);
    expect(find.text('City Water'), findsNothing);
    await tapText(tester, 'Undo');
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
  });

  testWidgets('snooze asks first, and the row stays when no time is chosen', (tester) async {
    final api = await pumpWithSwipes(tester, left: Swipe.none, right: Swipe.snooze);
    await swipe(tester, 'City Water', _right);
    await tester.tapAt(const Offset(5, 5));
    await tester.pumpAndSettle();
    expect(find.text('City Water'), findsOneWidget);

    await swipe(tester, 'City Water', _right);
    await tapText(tester, 'Tomorrow');
    expect(find.text('City Water'), findsNothing);
    expect(await snoozedUntil(api, 't_water'), isNotNull);
  });

  testWidgets('move takes the email to a label, and Undo takes the label off', (tester) async {
    final api = await pumpWithSwipes(tester, left: Swipe.move, right: Swipe.none);
    final name = (await api.labels()).values.first.first;
    final labelsBefore = (await api.thread('t_water')).labels;
    await swipe(tester, 'City Water', _left);
    await tester.tap(find.descendant(of: find.byType(SimpleDialog), matching: find.text(name)));
    await tester.pumpAndSettle();
    expect((await api.thread('t_water')).labels, allOf(contains(name), isNot(contains('INBOX'))));
    await tapText(tester, 'Undo');
    expect((await api.thread('t_water')).labels, unorderedEquals(labelsBefore));
  });

  testWidgets('None leaves the row where it is', (tester) async {
    final api = await pumpWithSwipes(tester, left: Swipe.none, right: Swipe.none);
    await swipe(tester, 'City Water', _right);
    await swipe(tester, 'City Water', _left);
    expect(find.text('City Water'), findsOneWidget);
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
  });

  testWidgets('a home server without the choice archives both ways', (tester) async {
    final api = await pumpWithSwipes(tester);
    await swipe(tester, 'City Water', _left);
    expect(await idsIn(api, MailView.archived), contains('t_water'));
    await swipe(tester, 'Maple Street Dental', _right);
    expect(await idsIn(api, MailView.archived), contains('t_dental'));
  });

  testWidgets('in Trash, delete is the way back to the inbox', (tester) async {
    final api = await pumpWithSwipes(tester, left: Swipe.delete, right: Swipe.snooze);
    await api.act('t_water', 'trash');
    await chooseFromMenu(tester, 'Trash');
    await swipe(tester, 'City Water', _right);
    expect(await idsIn(api, MailView.trash), ['t_water']);
    await swipe(tester, 'City Water', _left);
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
  });

  testWidgets('a new choice in Settings works at once', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.byTooltip('Account and settings'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Left swipe'), 200, scrollable: listScroller());
    await tester.pumpAndSettle();
    await tester.tap(find.byType(DropdownButton<Swipe>).last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete').last);
    await tester.pumpAndSettle();
    final settings = await api.settings();
    expect((settings.swipeLeft, settings.swipeRight), (Swipe.delete, Swipe.archive));
    await tester.pageBack();
    await tester.pumpAndSettle();
    await swipe(tester, 'City Water', _left);
    expect(await idsIn(api, MailView.trash), ['t_water']);
  });
}
