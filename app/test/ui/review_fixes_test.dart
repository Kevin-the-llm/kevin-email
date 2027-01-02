// Cases from the review of PR 10: failures that are not KevinBusy, an
// expired login on a pushed screen, drafts that must not be lost, proofread
// offsets, and Undo going back to where the thread came from.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/platform/link_opener.dart';
import 'package:kevinmail/ui/compose.dart';
import 'package:kevinmail/ui/links.dart';
import 'package:kevinmail/ui/look.dart';
import 'package:kevinmail/ui/search.dart';
import 'package:kevinmail/ui/sign_in.dart';
import 'package:kevinmail/ui/thread.dart';

import 'helpers.dart';

/// The login ran out while the person was writing.
class _SignedOutOnSave extends FakeMailApi {
  @override
  Future<Draft> saveDraft(Outgoing outgoing, {String? draftId}) async => throw const SignInAgain();
}

/// Home answers a second after the draft was sent to it.
class _SlowToSave extends FakeMailApi {
  @override
  Future<Draft> saveDraft(Outgoing outgoing, {String? draftId}) async {
    await Future<void>.delayed(const Duration(seconds: 1));
    return super.saveDraft(outgoing, draftId: draftId);
  }
}

/// Home can't be reached for sending, saving a draft or asking.
class _Offline extends FakeMailApi {
  @override
  Future<Draft> saveDraft(Outgoing outgoing, {String? draftId}) async => throw Exception('timeout');
  @override
  Future<String> send(Outgoing outgoing) async => throw Exception('connection reset');
  @override
  Future<AskAnswer> ask(String question, {String? account}) async => throw Exception('timeout');
  @override
  Future<Account> addAccount(AccountCreate create) async => throw Exception('timeout');
}

/// Search answers only when the test says so.
class _SlowSearch extends FakeMailApi {
  final waiting = Completer<void>();
  @override
  Future<SearchPage> search(String q, {String? account, String? from, DateTime? after, DateTime? before,
      bool? hasAttachment, String? label, String? cursor}) async {
    await waiting.future;
    return super.search(q);
  }
}

Future<void> pushScreen(WidgetTester tester, Widget screen) async {
  tester.view.physicalSize = phone;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      theme: mailTheme(),
      home: Builder(
        builder: (c) => Scaffold(
          body: TextButton(
            onPressed: () => Navigator.of(c).push(MaterialPageRoute<void>(builder: (_) => screen)),
            child: const Text('go'),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('go'));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('a network error on Send says so and Send works again', (tester) async {
    await pushScreen(
      tester,
      ComposeScreen(
        api: _Offline(),
        seed: const ComposeSeed(to: [FakeMailApi.dana], body: 'Hi'),
      ),
    );
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(find.textContaining("Can't reach home right now"), findsOneWidget);
    final send = tester.widget<FilledButton>(
      find.ancestor(of: find.text('Send'), matching: find.byWidgetPredicate((w) => w is FilledButton)),
    );
    expect(send.onPressed, isNotNull);
  });

  testWidgets('Send stops at a mistyped address instead of leaving that person out', (tester) async {
    final api = FakeMailApi();
    await pushScreen(tester, ComposeScreen(api: api));
    final to = find.widgetWithText(TextField, 'Add someone');
    await tester.enterText(to, 'dana@example.com, samexample.com');
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'Hi both');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent, isEmpty);
    expect(find.text('"samexample.com" is not a full email address.'), findsOneWidget);

    await tester.enterText(find.widgetWithText(TextField, 'samexample.com'), 'sam@example.com');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent.single.to.map((a) => a.email), ['dana@example.com', 'sam@example.com']);
  });

  test('typed recipients: names, separators and what is not an address', () {
    final typed = TypedRecipients.read('Dana Whitfield <dana@example.com>; sam@example.com kim@ @x bob');
    expect(typed.addresses.map((a) => (a.name, a.email)), [
      ('Dana Whitfield', 'dana@example.com'),
      ('', 'sam@example.com'),
    ]);
    expect(typed.wrong, ['kim@', '@x', 'bob']);

    final outlook = TypedRecipients.read('"Whitfield, Dana" <dana@example.com>, sam@example.com');
    expect(outlook.addresses.map((a) => (a.name, a.email)), [
      ('Whitfield, Dana', 'dana@example.com'),
      ('', 'sam@example.com'),
    ]);
    expect(outlook.wrong, isEmpty);
  });

  testWidgets('closing Compose saves a typed address that is not a chip yet', (tester) async {
    final api = FakeMailApi();
    await pushScreen(tester, ComposeScreen(api: api));
    await tester.enterText(find.widgetWithText(TextField, 'Add someone'), 'sam@example.com');
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'Long message');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(api.drafts.values.single.outgoing.to.single.email, 'sam@example.com');
  });

  testWidgets('closing Compose when the login is gone shows only the sign-in screen', (tester) async {
    await pumpApp(tester, api: _SignedOutOnSave());
    await tester.tap(find.text('Compose'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'Long message');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(find.text('Draft not saved'), findsNothing);
    expect(find.text('Sign in'), findsWidgets);
  });

  testWidgets('tapping Close twice closes only Compose', (tester) async {
    await pushScreen(tester, ComposeScreen(api: _SlowToSave(), seed: const ComposeSeed(to: [FakeMailApi.dana])));
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'Long message');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
    expect(find.text('go'), findsOneWidget);
  });

  testWidgets('closing Compose with no one to send to saves the draft', (tester) async {
    final api = FakeMailApi();
    await pushScreen(tester, ComposeScreen(api: api));
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'Long message');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(find.text('Saved to Drafts'), findsOneWidget);
    expect(api.drafts.values.single.outgoing.bodyText, 'Long message');
    expect(api.drafts.values.single.outgoing.to, isEmpty);
  });

  testWidgets('a draft that cannot be saved stays open until the person discards it', (tester) async {
    await pushScreen(tester, ComposeScreen(api: _Offline()));
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'Long message');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Keep writing'));
    await tester.pumpAndSettle();
    expect(find.text('Long message'), findsOneWidget);

    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Discard'));
    await tester.pumpAndSettle();
    expect(find.byType(ComposeScreen), findsNothing);
  });

  testWidgets('web: a reply that cannot be saved stays when another thread is tapped', (tester) async {
    await pumpApp(tester, size: desktop, api: _Offline());
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Write your message'), 'Count me in');
    await tester.tap(find.text('Maple Street Dental'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Keep writing'));
    await tester.pumpAndSettle();
    expect(find.text('Count me in'), findsOneWidget);
  });

  testWidgets('an expired login on an open thread shows sign-in on top', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    api.signedOut = true;
    await tester.tap(find.byTooltip('Mark unread'));
    await tester.pumpAndSettle();
    expect(find.text('Sign in with your Kevin login, the same one as Kevin chat.'), findsOneWidget);
    expect(find.text("Kevin's summary of 6 messages"), findsNothing);
  });

  testWidgets('Undo after deleting a thread opened from Kevin/Spam puts it back there', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.byTooltip('Open menu'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Kevin/Spam'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Prize Center'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Delete'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect((await api.threads(MailView.kevinSpam)).threads.any((t) => t.id == 't_prize'), isTrue);
    expect((await api.threads(MailView.forYou)).threads.any((t) => t.id == 't_prize'), isFalse);
  });

  testWidgets('Undo after archiving a thread opened from Kevin/Spam puts it back there', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.byTooltip('Open menu'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Kevin/Spam'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Prize Center'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Archive'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect((await api.threads(MailView.kevinSpam)).threads.any((t) => t.id == 't_prize'), isTrue);
    expect((await api.threads(MailView.forYou)).threads.any((t) => t.id == 't_prize'), isFalse);
  });

  testWidgets('Add account says so when home cannot be reached', (tester) async {
    await pushScreen(tester, AddAccountScreen(api: _Offline()));
    await tester.enterText(find.widgetWithText(TextField, 'Email address'), 'kid@example.com');
    await tester.enterText(find.widgetWithText(TextField, 'App password'), 'abcd efgh ijkl mnop');
    await tester.tap(find.text('Add account'));
    await tester.pumpAndSettle();
    expect(find.textContaining("Can't reach home right now"), findsOneWidget);
  });

  testWidgets('clearing the search box while a search runs stops the spinner', (tester) async {
    final api = _SlowSearch();
    await pushScreen(tester, SearchScreen(api: api));
    await tester.enterText(find.byType(TextField).first, 'abc');
    await tester.pump(const Duration(seconds: 1));
    await tester.enterText(find.byType(TextField).first, '');
    await tester.pump(const Duration(seconds: 1));
    api.waiting.complete();
    await tester.pumpAndSettle();
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets('web: archiving a thread saves its inline reply', (tester) async {
    final api = await pumpApp(tester, size: desktop);
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Write your message'), 'Count me in');
    await tester.tap(find.byTooltip('Archive'));
    await tester.pumpAndSettle();
    expect(api.drafts.values.single.outgoing.bodyText, startsWith('Count me in\n\nOn Dec '));
  });

  testWidgets('Ask failing for another reason does not spin forever', (tester) async {
    await pushScreen(tester, SearchScreen(api: _Offline(), initial: 'when is dinner?'));
    expect(find.textContaining("Kevin couldn't answer right now"), findsOneWidget);
  });

  testWidgets('web: switching threads saves the inline reply', (tester) async {
    final api = await pumpApp(tester, size: desktop);
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Write your message'), 'Count me in');
    await tester.tap(find.text('Maple Street Dental'));
    await tester.pumpAndSettle();
    expect(api.drafts.values.single.outgoing.bodyText, startsWith('Count me in\n\nOn Dec '));
  });

  group('usableFixes', () {
    Fix fix(int s, int e, String o, String r) => Fix(start: s, end: e, original: o, replacement: r);

    test('keeps fixes that match', () {
      expect(usableFixes('I got it', [fix(2, 5, 'got', 'have')]).single.start, 2);
    });

    test('maps code point offsets past an emoji', () {
      const text = '😀 I got it';
      // The server counts the emoji as one character: "got" starts at 4.
      final f = usableFixes(text, [fix(4, 7, 'got', 'have')]).single;
      expect(text.substring(f.start, f.end), 'got');
    });

    test('drops fixes whose original is not there, and overlaps', () {
      final out = usableFixes('ok then ok', [fix(0, 2, 'ok', 'OK'), fix(1, 4, 'k t', 'x'), fix(3, 7, 'nope', 'y')]);
      expect(out.map((f) => f.original), ['ok']);
    });
  });

  testWidgets('a quick action shows where its link goes before opening it', (tester) async {
    final opened = <Uri>[];
    final realOpen = openInBrowser;
    openInBrowser = (address) async {
      opened.add(address);
      return true;
    };
    addTearDown(() => openInBrowser = realOpen);
    await pumpApp(tester);
    await tester.scrollUntilVisible(find.text('Unsubscribe'), 200, scrollable: listScroller());
    await tester.drag(listScroller(), const Offset(0, -300));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Track package'));
    await tester.pumpAndSettle();
    expect(find.text('track.example.com'), findsOneWidget);
    // Same site as the sender (example.com), so no warning.
    expect(find.textContaining("That isn't the sender's site"), findsNothing);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(opened, isEmpty);

    await tester.tap(find.text('Track package'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Open link'));
    await tester.pumpAndSettle();
    expect(opened.single.host, 'track.example.com');
  });

  test('siteOf compares the last two labels', () {
    expect(siteOf('news@mail.weeklyloaf.example.com'), 'example.com');
    expect(siteOf('pay-fee.example.xyz'), 'example.xyz');
    expect(siteOf('orders@shop.test') == siteOf('track.carrier.test'), isFalse);
  });

  testWidgets('a harmless reply does not hide an earlier phishing message', (tester) async {
    tester.view.physicalSize = phone;
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final api = _PhishThenReply();
    await tester.pumpWidget(
      MaterialApp(
        theme: mailTheme(),
        home: ThreadScreen(api: api, threadId: 't_parcel'),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Kevin thinks this is phishing'), findsOneWidget);
  });
}

/// The parcel thread, with a later safe message after the phishing one.
class _PhishThenReply extends FakeMailApi {
  @override
  Future<Thread> thread(String threadId, {bool trash = false}) async {
    final t = await super.thread(threadId);
    final bad = t.messages.single;
    final reply = Message(
      id: 'm_reply',
      threadId: t.id,
      accountId: t.accountId,
      from: FakeMailApi.dana,
      to: const [FakeMailApi.me_],
      cc: const [],
      date: bad.date.add(const Duration(hours: 1)),
      subject: 'Re: ${t.subject}',
      bodyText: 'Is this real?',
      links: const [],
      attachments: const [],
      seen: true,
      starred: false,
      labels: t.labels,
      kevin: const KevinMark(verdict: Verdict.ok),
      senderVerified: true,
    );
    return Thread(id: t.id, accountId: t.accountId, subject: t.subject, labels: t.labels, messages: [bad, reply]);
  }
}
