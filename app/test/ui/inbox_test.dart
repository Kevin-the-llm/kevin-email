import 'package:flutter/material.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/ui/look.dart';

import 'helpers.dart';

void main() {
  testWidgets('For you groups mail the way the design does', (tester) async {
    await pumpApp(tester);
    expect(find.text('Search or ask your inbox'), findsOneWidget);
    expect(find.text('For you'), findsOneWidget);
    expect(find.textContaining("Kevin's briefing"), findsOneWidget);
    expect(find.text('4 emails need you today. 2 can wait, and 2 went to Kevin/Spam.'), findsOneWidget);

    final needs = tester.getTopLeft(find.text('Needs you')).dy;
    final check = tester.getTopLeft(find.text('Check first')).dy;
    final wait = tester.getTopLeft(find.text('Can wait')).dy;
    expect(needs < check && check < wait, isTrue);
    expect(tester.getTopLeft(find.textContaining('Dana Whitfield')).dy, inInclusiveRange(needs, check));
    expect(tester.getTopLeft(find.text('Parcel Support')).dy, inInclusiveRange(check, wait));

    expect(find.text('Dana asked you a question'), findsOneWidget);
    expect(find.text('To do: confirm by Wednesday'), findsOneWidget);
    expect(find.text('Possible phishing, links are off'), findsOneWidget);
    // Spam never shows in For you.
    expect(find.text('Prize Center'), findsNothing);
  });

  testWidgets('quick actions and Unread', (tester) async {
    await pumpApp(tester);
    await tester.scrollUntilVisible(find.text('Track package'), 200, scrollable: listScroller());
    await tester.scrollUntilVisible(find.text('Unsubscribe'), 200, scrollable: listScroller());

    await tester.ensureVisible(find.text('Unread')); // the chip row scrolls on a phone
    await tester.tap(find.text('Unread'));
    await tester.pumpAndSettle();
    expect(find.text('Needs you'), findsNothing);
    expect(find.text('Trailhead Outfitters'), findsNothing); // already read
  });

  testWidgets('swiping archives with undo', (tester) async {
    final api = await pumpApp(tester);
    await tester.drag(find.text('City Water'), const Offset(-500, 0));
    await tester.pumpAndSettle();
    expect(find.text('City Water'), findsNothing);
    expect(find.descendant(of: find.byType(SnackBar), matching: find.text('Archived')), findsOneWidget);
    final page = await api.threads(MailView.forYou);
    expect(page.threads.any((t) => t.id == 't_water'), isFalse);
  });

  testWidgets('Inbox and Archived chips, and swiping back to the inbox', (tester) async {
    final api = await pumpApp(tester);
    await api.act('t_water', 'archive');

    await tester.tap(find.widgetWithText(TextButton, 'Inbox'));
    await tester.pumpAndSettle();
    expect(find.text('Needs you'), findsNothing); // newest first, no Kevin groups
    expect(find.text('City Water'), findsNothing);

    await tester.ensureVisible(find.widgetWithText(TextButton, 'Archived'));
    await tester.tap(find.widgetWithText(TextButton, 'Archived'));
    await tester.pumpAndSettle();
    expect(find.text('City Water'), findsOneWidget);
    expect(find.text('Prize Center'), findsNothing); // spam is not archived mail

    await tester.drag(find.text('City Water'), const Offset(-500, 0));
    await tester.pumpAndSettle();
    expect(find.text('City Water'), findsNothing);
    expect(find.descendant(of: find.byType(SnackBar), matching: find.text('Moved to Inbox')), findsOneWidget);
    final inbox = await api.threads(MailView.inbox);
    expect(inbox.threads.any((t) => t.id == 't_water'), isTrue);
  });

  testWidgets('a live event refreshes the list', (tester) async {
    final api = await pumpApp(tester);
    await api.act('t_dental', 'archive');
    api.emit(MailEvent(id: '1', type: 'thread_changed', at: DateTime.utc(2026, 12, 5), threadId: 't_dental'));
    await tester.pumpAndSettle();
    expect(find.text('Maple Street Dental'), findsNothing);
  });

  testWidgets('the menu reaches Kevin/Spam and Settings', (tester) async {
    await pumpApp(tester);
    await tester.tap(find.byTooltip('Open menu'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Kevin/Spam'));
    await tester.pumpAndSettle();
    expect(find.text('Prize Center'), findsOneWidget);
  });

  testWidgets('dark theme follows Settings', (tester) async {
    await pumpApp(tester);
    await tester.tap(find.byTooltip('Account and settings'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Dark'), 100, scrollable: listScroller());
    await tester.pumpAndSettle();
    await tester.tap(find.text('Dark'));
    await tester.pumpAndSettle();
    final ctx = tester.element(find.text('Settings').first);
    expect(Theme.of(ctx).brightness, Brightness.dark);
    expect(Theme.of(ctx).extension<MailPalette>(), MailPalette.dark);
  });

  testWidgets('meets tap-target and contrast guidelines', (tester) async {
    final handle = tester.ensureSemantics();
    await pumpApp(tester);
    await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
    await expectLater(tester, meetsGuideline(textContrastGuideline));
    await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
    handle.dispose();
  });

  testWidgets('dark theme meets the contrast guideline too', (tester) async {
    final handle = tester.ensureSemantics();
    final api = FakeMailApi();
    await api.saveSettings(
      const Settings(
        backgroundReading: true,
        spamProtection: true,
        briefing: true,
        briefingTime: '08:00',
        theme: 'dark',
      ),
    );
    await pumpApp(tester, api: api);
    expect(Theme.of(tester.element(find.text('Needs you'))).brightness, Brightness.dark);
    await expectLater(tester, meetsGuideline(textContrastGuideline));
    handle.dispose();
  });
}
