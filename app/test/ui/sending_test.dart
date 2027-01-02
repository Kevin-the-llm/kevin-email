// Cc and Bcc, Undo after Send, and mail that could not be sent.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/outbox_card.dart';

import 'helpers.dart';

Finder inputOf(String row) => find.byKey(ValueKey('$row input'));

Iterable<String> emails(List<Address> people) => people.map((person) => person.email);

void main() {
  Future<void> writeTo(WidgetTester tester, String address) async {
    await tester.tap(find.text('Compose'));
    await tester.pumpAndSettle();
    await tester.enterText(inputOf('To'), address);
    await tester.enterText(find.widgetWithText(TextField, 'Write your message'), 'See you there');
  }

  for (final size in [phone, desktop]) {
    testWidgets('Cc and Bcc go out with the email, $size', (tester) async {
      final api = await pumpApp(tester, size: size);
      await writeTo(tester, 'pat@example.com');
      expect(inputOf('Bcc'), findsNothing);
      await tester.tap(find.text('Cc/Bcc'));
      await tester.pumpAndSettle();
      await tester.enterText(inputOf('Cc'), 'lee@example.com');
      await tester.enterText(inputOf('Bcc'), 'kim@example.com');
      await tester.tap(find.text('Send'));
      await tester.pumpAndSettle();
      final sent = api.sent.single;
      expect(emails(sent.to), ['pat@example.com']);
      expect(emails(sent.cc), ['lee@example.com']);
      expect(emails(sent.bcc), ['kim@example.com']);
    });

    testWidgets('Undo opens the email again, with its Bcc, $size', (tester) async {
      final api = await pumpApp(tester, size: size);
      await writeTo(tester, 'pat@example.com');
      await tester.tap(find.text('Cc/Bcc'));
      await tester.pumpAndSettle();
      await tester.enterText(inputOf('Bcc'), 'kim@example.com');
      await tester.tap(find.text('Send'));
      await tester.pumpAndSettle();
      expect(find.text('Sending…'), findsOneWidget);
      await tester.tap(find.text('Undo'));
      await tester.pumpAndSettle();
      expect(api.sent, isEmpty);
      expect(find.text('See you there'), findsOneWidget);
      expect(find.text('pat@example.com'), findsOneWidget);
      expect(find.text('kim@example.com'), findsOneWidget);

      await tester.tap(find.text('Send'));
      await tester.pumpAndSettle();
      expect(emails(api.sent.single.bcc), ['kim@example.com']);
      expect(api.drafts, isEmpty);
    });
  }

  testWidgets('a Bcc alone is enough, and a wrong one stops the email', (tester) async {
    final api = await pumpApp(tester);
    await writeTo(tester, '');
    await tester.tap(find.text('Cc/Bcc'));
    await tester.pumpAndSettle();
    await tester.enterText(inputOf('Bcc'), 'kim');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(find.text('"kim" is not a full email address.'), findsOneWidget);
    expect(api.sent, isEmpty);
    await tester.enterText(inputOf('Bcc'), 'kim@example.com');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(emails(api.sent.single.bcc), ['kim@example.com']);
  });

  testWidgets('Undo is there for as long as the setting says', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.byTooltip('Account and settings'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Undo send'), 200, scrollable: listScroller());
    await tester.ensureVisible(find.text('5 seconds'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('5 seconds'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('20 seconds').last);
    await tester.pumpAndSettle();
    expect((await api.settings()).undoSendSeconds, 20);
    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();

    await writeTo(tester, 'pat@example.com');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 15));
    expect(find.text('Undo'), findsOneWidget);
    await tester.pump(const Duration(seconds: 6));
    await tester.pumpAndSettle();
    expect(find.text('Undo'), findsNothing);
  });

  testWidgets('an older server has sent it, so there is no Undo', (tester) async {
    await pumpApp(tester, api: FakeMailApi()..hasOutbox = false);
    await writeTo(tester, 'pat@example.com');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(find.text('Sent'), findsOneWidget);
    expect(find.text('Undo'), findsNothing);
  });

  testWidgets("the web's inline reply can go to a Cc too", (tester) async {
    final api = await pumpApp(tester, size: desktop);
    await tester.tap(find.text('Please confirm your cleaning on Thursday'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Cc/Bcc'));
    await tester.tap(find.text('Cc/Bcc'));
    await tester.pumpAndSettle();
    await tester.enterText(inputOf('Cc'), 'lee@example.com');
    await tester.enterText(find.widgetWithText(TextField, 'Write your message'), 'Yes');
    await tester.ensureVisible(find.text('Send'));
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(emails(api.sent.single.to), ['office@maplestreetdental.example.com']);
    expect(emails(api.sent.single.cc), ['lee@example.com']);
  });

  group('mail that was not sent', () {
    OutboxMail mail(String id, OutboxState state, String problem) => OutboxMail(
      id: id,
      accountId: 'a_gmail',
      state: state,
      sendAt: DateTime.utc(2026, 12, 5, 18),
      secondsLeft: 0,
      isScheduled: false,
      to: const [FakeMailApi.dana],
      subject: 'Fence',
      snippet: 'Any news?',
      problem: problem,
    );

    testWidgets('shows above the list, and can be edited or tried again', (tester) async {
      final api = FakeMailApi()
        ..outboxMail.addAll([
          mail('o_1', OutboxState.failed, 'The address does not exist.'),
          mail('o_2', OutboxState.waiting, 'Could not reach the mail server.'),
          mail('o_3', OutboxState.waiting, ''),
        ]);
      await pumpApp(tester, api: api);
      expect(find.byType(OutboxCard), findsNWidgets(2));
      expect(find.text('The address does not exist.'), findsOneWidget);
      await tester.tap(find.text('Try now').last);
      await tester.pumpAndSettle();
      expect(api.outboxCalls, ['now/o_2']);
      await tester.tap(find.text('Edit'));
      await tester.pumpAndSettle();
      expect(api.outboxCalls.last, 'back/o_1');
      expect(find.widgetWithText(TextField, 'Any news?'), findsOneWidget);
    });

    testWidgets('one that may have gone says so', (tester) async {
      final api = FakeMailApi()..outboxMail.add(mail('o_1', OutboxState.unclear, 'Look in Sent.'));
      await pumpApp(tester, api: api);
      expect(find.text('This may have been sent'), findsOneWidget);
      expect(find.text('Send again'), findsOneWidget);
    });
  });
}
