import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';

import 'helpers.dart';

const messageId = 'm_t_cabin_6';

Invitation invitation({
  String method = 'REQUEST',
  String start = '2027-01-08T19:00',
  String end = '2027-01-08T21:00',
  bool allDay = false,
  bool isOutdated = false,
  List<InvitedGuest> guests = const [],
}) => Invitation(
  method: method,
  title: 'Dinner with the Parks',
  location: 'Harbor Inn',
  start: start,
  end: end,
  allDay: allDay,
  timeZone: allDay ? null : 'America/New_York',
  organizer: FakeMailApi.dana,
  guests: guests,
  isOutdated: isOutdated,
);

/// A home where the calendar can't take the answer.
class RefusingApi extends FakeMailApi {
  @override
  Future<void> answerInvitation(String messageId, String answer, {String note = ''}) async =>
      throw const MailRefused("Kevin Calendar can't be reached right now.");
}

Future<FakeMailApi> openInvitation(WidgetTester tester, Invitation found, {FakeMailApi? api, Size size = phone}) async {
  final fake = api ?? FakeMailApi();
  fake.invitations[messageId] = found;
  await pumpApp(tester, api: fake, size: size);
  await tester.tap(find.textContaining('Dana Whitfield').first);
  await tester.pumpAndSettle();
  await tester.ensureVisible(find.text('Dinner with the Parks'));
  await tester.pumpAndSettle();
  return fake;
}

Finder answerButton(String label) => find.widgetWithText(OutlinedButton, label);

void main() {
  for (final size in [phone, desktop]) {
    testWidgets('an invitation says what, when and where at ${size.width}', (tester) async {
      await openInvitation(tester, invitation(), size: size);
      expect(find.text('Dana Whitfield invites you'), findsOneWidget);
      expect(find.text('Friday, January 8, 2027, 7:00 PM to 9:00 PM'), findsOneWidget);
      expect(find.text('New York time'), findsOneWidget);
      expect(find.text('Harbor Inn'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('an answer goes out with a note', (tester) async {
    final api = await openInvitation(tester, invitation());
    await tester.tap(find.text('Add a note'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Note, sent with your answer'), 'I bring wine');
    await tester.ensureVisible(answerButton('Yes'));
    await tester.tap(answerButton('Yes'));
    await tester.pumpAndSettle();
    expect(api.invitationAnswers, ['$messageId/accepted/I bring wine']);
    expect(find.text('Your answer was sent.'), findsOneWidget);
    expect(find.text('Note, sent with your answer'), findsNothing);
  });

  testWidgets('a refused answer says why and keeps the note', (tester) async {
    await openInvitation(tester, invitation(), api: RefusingApi());
    await tester.tap(find.text('Add a note'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(answerButton('No'));
    await tester.tap(answerButton('No'));
    await tester.pumpAndSettle();
    expect(find.text("Kevin Calendar can't be reached right now."), findsOneWidget);
    expect(find.text('Note, sent with your answer'), findsOneWidget);
  });

  testWidgets('whole days end on the last one', (tester) async {
    await openInvitation(tester, invitation(allDay: true, start: '2027-01-08', end: '2027-01-11'));
    expect(find.text('Fri, Jan 8 to Sun, Jan 10'), findsOneWidget);
  });

  testWidgets('a cancellation asks nothing', (tester) async {
    await openInvitation(tester, invitation(method: 'CANCEL'));
    expect(find.text('This event was cancelled'), findsOneWidget);
    expect(answerButton('Yes'), findsNothing);
  });

  testWidgets('a guest\'s answer shows their note', (tester) async {
    const sam = InvitedGuest(address: FakeMailApi.sam, answer: 'declined', note: 'Next time!');
    await openInvitation(tester, invitation(method: 'REPLY', guests: [sam]));
    expect(find.text('Sam Okafor said no'), findsOneWidget);
    expect(find.text('"Next time!"'), findsOneWidget);
    expect(answerButton('Yes'), findsNothing);
  });

  testWidgets('an older invitation can not be answered', (tester) async {
    await openInvitation(tester, invitation(isOutdated: true));
    expect(find.text('A newer email about this event came since'), findsOneWidget);
    expect(answerButton('Yes'), findsNothing);
  });
}
