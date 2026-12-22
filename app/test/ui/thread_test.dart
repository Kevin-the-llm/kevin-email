import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/ui/inbox.dart';

import 'helpers.dart';

Future<FakeMailApi> openCabin(WidgetTester tester, {FakeMailApi? api}) async {
  final fake = await pumpApp(tester, api: api);
  await tester.tap(find.textContaining('Dana Whitfield'));
  await tester.pumpAndSettle();
  return fake;
}

void main() {
  testWidgets('thread shows Kevin summary, messages and suggested replies', (tester) async {
    await openCabin(tester);
    expect(find.text("Re: Cabin weekend, who's bringing what"), findsOneWidget);
    expect(find.text("Kevin's summary of 6 messages"), findsOneWidget);
    expect(find.text('Made on your home server. Check the messages for details.'), findsOneWidget);
    expect(find.text('5 earlier messages'), findsOneWidget);
    expect(find.textContaining('Kevin checked this thread: looks OK'), findsNothing); // tooltip only
    expect(find.byTooltip('Kevin checked this thread: looks OK. Ask Kevin'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Happy to! Chili and firewood are on me.'),
      100,
      scrollable: listScroller(),
    );
    expect(find.text("Kevin's suggested replies. A tap starts your draft."), findsOneWidget);

    await tester.ensureVisible(find.text('Hide'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Hide'));
    await tester.pumpAndSettle();
    expect(find.text("Show Kevin's summary"), findsOneWidget);
  });

  testWidgets('an earlier message opens in full and closes again', (tester) async {
    await openCabin(tester);
    await tester.tap(find.text('5 earlier messages'));
    await tester.pumpAndSettle();
    final words = find.widgetWithText(SelectableText, 'Earlier message 1 about the cabin.');
    int? linesShown() => tester.widget<SelectableText>(words).maxLines;
    expect(linesShown(), 3);

    await tester.tap(words);
    await tester.pumpAndSettle();
    expect(linesShown(), isNull);

    await tester.tap(find.byTooltip('Show less').first);
    await tester.pumpAndSettle();
    expect(linesShown(), 3);

    await tester.tap(find.byTooltip('Show the whole message').first);
    await tester.pumpAndSettle();
    expect(linesShown(), isNull);
  });

  testWidgets('opening marks the thread read', (tester) async {
    final api = await openCabin(tester);
    final t = (await api.threads(MailView.all)).threads.firstWhere((t) => t.id == 't_cabin');
    expect(t.unread, isFalse);
  });

  testWidgets('Kevin busy shows a retry, not an error', (tester) async {
    await openCabin(tester, api: FakeMailApi(kevinBusy: true));
    expect(find.text('Kevin is busy right now.'), findsOneWidget);
    expect(find.text('Try again'), findsOneWidget);
    expect(find.text('Happy to! Chili and firewood are on me.'), findsNothing);
  });

  testWidgets('a suggested reply starts a draft; only Send sends', (tester) async {
    final api = await openCabin(tester);
    await tester.scrollUntilVisible(
      find.text('Happy to! Chili and firewood are on me.'),
      100,
      scrollable: listScroller(),
    );
    await tester.ensureVisible(find.text('Happy to! Chili and firewood are on me.'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Happy to! Chili and firewood are on me.'));
    await tester.pumpAndSettle();
    expect(find.text('Reply'), findsWidgets);
    expect(find.text('Help me write'), findsOneWidget);
    expect(find.text('Kevin writes into your draft. Only you can send.'), findsOneWidget);
    final body = tester.widget<TextField>(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8));
    expect(body.controller!.text, 'Hi Dana,\n\nHappy to! Chili and firewood are on me.\n\nAlex');
    // The person's own address is not in To; Dana and Sam are.
    expect(find.text('Dana Whitfield'), findsOneWidget);
    expect(find.text('Sam Okafor'), findsOneWidget);

    // Kevin rewriting never sends.
    await tester.tap(find.text('Friendlier'));
    await tester.pumpAndSettle();
    expect(api.sent, isEmpty);

    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent, hasLength(1));
    expect(api.sent.single.inReplyTo, 'm_t_cabin_6');
    expect(api.sent.single.to.map((a) => a.email), ['dana@example.com', 'sam@example.com']);
    expect(api.sent.single.bodyText, contains("Can't wait!"));
    expect(find.text('Sent'), findsOneWidget);
  });

  testWidgets('archive closes the thread with undo', (tester) async {
    final api = await openCabin(tester);
    await tester.tap(find.byTooltip('Archive'));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byType(SnackBar), matching: find.text('Archived')), findsOneWidget);
    expect(find.text('For you'), findsOneWidget);
    expect((await api.threads(MailView.forYou)).threads.any((t) => t.id == 't_cabin'), isFalse);
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect((await api.threads(MailView.forYou)).threads.any((t) => t.id == 't_cabin'), isTrue);
  });

  testWidgets('the Archived message closes by itself after 10 seconds, also over the next mail', (tester) async {
    await openCabin(tester);
    await tester.tap(find.byTooltip('Archive'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(ThreadRow).first);
    await tester.pumpAndSettle();
    expect(find.byTooltip('Archive'), findsOneWidget);

    await tester.pump(const Duration(seconds: 8));
    expect(find.byType(SnackBar), findsOneWidget);
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
    expect(find.byType(SnackBar), findsNothing);
  });

  testWidgets('an archived thread offers Move to Inbox instead of Archive', (tester) async {
    final api = FakeMailApi();
    await api.act('t_cabin', 'archive');
    await pumpApp(tester, api: api);
    await tester.ensureVisible(find.widgetWithText(TextButton, 'Archived'));
    await tester.tap(find.widgetWithText(TextButton, 'Archived'));
    await tester.pumpAndSettle();
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('Archive'), findsNothing);
    await tester.tap(find.byTooltip('Move to Inbox'));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byType(SnackBar), matching: find.text('Moved to Inbox')), findsOneWidget);
    expect((await api.threads(MailView.inbox)).threads.any((t) => t.id == 't_cabin'), isTrue);
  });

  testWidgets('a thread of only your sent mail keeps Archive, not Move to Inbox', (tester) async {
    final api = FakeMailApi();
    await api.act('t_cabin', 'move', label: 'SENT');
    await pumpApp(tester, api: api);
    await tester.tap(find.byTooltip('Open menu'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Sent'));
    await tester.pumpAndSettle();
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('Move to Inbox'), findsNothing);
    expect(find.byTooltip('Archive'), findsOneWidget);
  });

  testWidgets('phishing: warning, links off, reply off, move to Kevin/Spam', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.text('Parcel Support'));
    await tester.pumpAndSettle();
    expect(find.text('Kevin thinks this is phishing'), findsOneWidget);
    expect(find.textContaining('Failed sender check (DMARC)'), findsOneWidget);
    expect(find.textContaining("Link doesn't match"), findsOneWidget);
    expect(find.textContaining('First email from this sender'), findsOneWidget);
    expect(find.text('help@parcel-support.example.net, not verified'), findsOneWidget);
    expect(find.text('Pictures are turned off'), findsOneWidget);
    expect(find.text('Link is off'), findsOneWidget);
    expect(screenText(tester), contains('pay-fee.example.xyz'));
    final reply = tester.widget<FilledButton>(
      find.ancestor(of: find.text('Reply is off'), matching: find.byWidgetPredicate((w) => w is FilledButton)),
    );
    expect(reply.onPressed, isNull);

    await tester.tap(find.text('Move to Kevin/Spam'));
    await tester.pumpAndSettle();
    expect(find.text('Moved to Kevin/Spam'), findsOneWidget);
    expect((await api.threads(MailView.kevinSpam)).threads.any((t) => t.id == 't_parcel'), isTrue);
  });

  testWidgets("phishing: It's safe shows the normal thread", (tester) async {
    await pumpApp(tester);
    await tester.tap(find.text('Parcel Support'));
    await tester.pumpAndSettle();
    await tester.tap(find.text("It's safe"));
    await tester.pumpAndSettle();
    expect(find.text('Mark this as safe?'), findsOneWidget);
    await tester.tap(find.text("It's safe").last);
    await tester.pumpAndSettle();
    expect(find.text('Kevin thinks this is phishing'), findsNothing);
    expect(find.byTooltip('Reply'), findsOneWidget);
  });
}
