// Snoozing: away from the inbox, in a list of its own, and back by hand.
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/later.dart';
import 'package:kevinmail/ui/widgets.dart';

import 'helpers.dart';
import 'selecting_test.dart' show chooseFromMenu, idsIn, tapButton;

Future<void> tapText(WidgetTester tester, String words) async {
  await tester.tap(find.text(words));
  await tester.pumpAndSettle();
}

Future<DateTime?> snoozedUntil(FakeMailApi api, String threadId) async => (await api.thread(threadId)).snoozedUntil;

/// A home from before snoozing.
class OlderHome extends FakeMailApi {
  @override
  Future<ThreadSummary> act(String threadId, String action, {String? label, DateTime? until}) async {
    if (action == 'snooze') throw const MailRefused('Your home server needs an update before it can snooze.');
    return super.act(threadId, action, label: label, until: until);
  }
}

void main() {
  final inAWeek = DateTime(2026, 12, 12, 8);

  testWidgets('an open email is snoozed, and Undo brings it back', (tester) async {
    final api = await pumpApp(tester);
    await tapText(tester, 'City Water');
    await tapButton(tester, 'More');
    await tapText(tester, 'Snooze');
    await tapText(tester, 'Tomorrow');
    expect(find.text('Snoozed until tomorrow at 8:00 AM'), findsOneWidget);
    expect(find.text('City Water'), findsNothing);
    final tomorrow = mailNow().toLocal().add(const Duration(days: 1));
    expect(await snoozedUntil(api, 't_water'), DateTime(tomorrow.year, tomorrow.month, tomorrow.day, 8));
    expect(await idsIn(api, MailView.archived), isNot(contains('t_water')));

    await tapText(tester, 'Undo');
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
    expect(await snoozedUntil(api, 't_water'), isNull);
  });

  testWidgets('several are snoozed together', (tester) async {
    final api = await pumpApp(tester);
    await tester.longPress(find.text('City Water'));
    await tester.pumpAndSettle();
    await tapText(tester, 'Maple Street Dental');
    await tapButton(tester, 'Snooze');
    await tapText(tester, 'Tomorrow');
    expect(find.text('2 snoozed until tomorrow at 8:00 AM'), findsOneWidget);
    expect(await idsIn(api, MailView.snoozed), unorderedEquals(['t_water', 't_dental']));
    await tapText(tester, 'Undo');
    expect(await idsIn(api, MailView.inbox), containsAll(['t_water', 't_dental']));
  });

  testWidgets('the list says until when, and the time can change', (tester) async {
    final api = await pumpApp(tester);
    await api.act('t_water', 'snooze', until: inAWeek);
    await chooseFromMenu(tester, 'Snoozed');
    expect(find.text('Snoozed until Sat, Dec 12 at 8:00 AM'), findsOneWidget);
    await tapText(tester, 'City Water');
    expect(find.text('Snoozed until Sat, Dec 12 at 8:00 AM'), findsOneWidget);
    await tapButton(tester, 'More');
    await tapText(tester, 'Change snooze time');
    await tapText(tester, 'Tomorrow');
    await tapText(tester, 'Undo');
    expect(await snoozedUntil(api, 't_water'), inAWeek);
  });

  testWidgets('deleting or moving snoozed mail can be undone to the same time', (tester) async {
    final api = await pumpApp(tester);
    await api.act('t_water', 'snooze', until: inAWeek);
    await chooseFromMenu(tester, 'Snoozed');
    await tester.longPress(find.text('City Water'));
    await tester.pumpAndSettle();
    await tapButton(tester, 'Delete');
    expect(await idsIn(api, MailView.trash), ['t_water']);
    await tapText(tester, 'Undo');
    expect(await snoozedUntil(api, 't_water'), inAWeek);

    await tester.drag(find.text('City Water'), const Offset(600, 0));
    await tester.pumpAndSettle();
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
    await tapText(tester, 'Undo');
    expect(await snoozedUntil(api, 't_water'), inAWeek);
  });

  testWidgets('an older home server leaves the email where it is', (tester) async {
    final api = await pumpApp(tester, api: OlderHome());
    await tapText(tester, 'City Water');
    await tapButton(tester, 'More');
    await tapText(tester, 'Snooze');
    await tapText(tester, 'Tomorrow');
    expect(find.textContaining('needs an update'), findsOneWidget);
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
  });

  test('the times that are offered', () {
    List<String> names(DateTime now) => [for (final choice in snoozeChoices(now)) choice.name];
    expect(names(DateTime(2026, 12, 2, 9)), ['Later today', 'Tomorrow', 'This weekend', 'Next week']);
    expect(names(DateTime(2026, 12, 4, 17)), ['Tomorrow', 'Next week']); // a Friday evening
    expect(names(DateTime(2026, 12, 6, 9)), ['Later today', 'Tomorrow']); // a Sunday
    final choices = snoozeChoices(DateTime(2026, 12, 2, 9));
    expect(
      [for (final choice in choices) choice.time],
      [DateTime(2026, 12, 2, 18), DateTime(2026, 12, 3, 8), DateTime(2026, 12, 5, 8), DateTime(2026, 12, 7, 8)],
    );
  });
}
