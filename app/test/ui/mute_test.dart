// Muting: away from the inbox, and marked as muted until it is taken back.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';

import 'helpers.dart';
import 'selecting_test.dart' show chooseFromMenu, idsIn, tapButton;
import 'snooze_test.dart' show snoozedUntil, tapText;

/// A home from before muting, which says nothing about it.
class OlderHome extends FakeMailApi {
  @override
  Future<Thread> thread(String threadId, {bool trash = false}) async {
    final thread = await super.thread(threadId, trash: trash);
    return Thread(
      id: thread.id,
      accountId: thread.accountId,
      subject: thread.subject,
      labels: thread.labels,
      messages: thread.messages,
    );
  }
}

void main() {
  Future<bool> isMuted(FakeMailApi api, String threadId) async => (await api.thread(threadId)).muted!;

  testWidgets('an open email is muted, unmuted, and Undo brings it back', (tester) async {
    final api = await pumpApp(tester);
    await tapText(tester, 'City Water');
    await tapButton(tester, 'More');
    await tapText(tester, 'Mute');
    expect(find.text('Muted'), findsOneWidget);
    expect(find.text('City Water'), findsNothing);
    expect(await isMuted(api, 't_water'), isTrue);
    await tapText(tester, 'Undo');
    expect(await isMuted(api, 't_water'), isFalse);
    expect(await idsIn(api, MailView.inbox), contains('t_water'));

    await api.act('t_water', 'mute');
    await chooseFromMenu(tester, 'Archived');
    expect(find.byIcon(Icons.notifications_off_outlined), findsOneWidget);
    await tapText(tester, 'City Water');
    await tapButton(tester, 'More');
    await tapText(tester, 'Unmute');
    expect(await isMuted(api, 't_water'), isFalse);
    expect(await idsIn(api, MailView.archived), contains('t_water'));
  });

  testWidgets('several are muted together, and Undo keeps an earlier snooze', (tester) async {
    final api = await pumpApp(tester);
    final inAWeek = DateTime(2026, 12, 12, 8);
    await api.act('t_water', 'snooze', until: inAWeek);
    await chooseFromMenu(tester, 'All mail');
    await tester.longPress(find.text('City Water'));
    await tester.pumpAndSettle();
    await tapText(tester, 'Maple Street Dental');
    await tapButton(tester, 'More');
    await tapText(tester, 'Mute');
    expect(find.text('2 muted'), findsOneWidget);
    expect(await isMuted(api, 't_dental'), isTrue);
    await tapText(tester, 'Undo');
    expect(await isMuted(api, 't_water'), isFalse);
    expect(await snoozedUntil(api, 't_water'), inAWeek);
    expect(await idsIn(api, MailView.inbox), contains('t_dental'));
  });

  testWidgets('an older home server offers no Mute', (tester) async {
    await pumpApp(tester, api: OlderHome());
    await tapText(tester, 'City Water');
    await tapButton(tester, 'More');
    expect(find.text('Snooze'), findsOneWidget);
    expect(find.text('Mute'), findsNothing);
  });
}
