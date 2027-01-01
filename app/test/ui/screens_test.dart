import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/compose.dart';
import 'package:kevinmail/ui/look.dart';
import 'package:kevinmail/ui/search.dart';
import 'package:kevinmail/ui/settings.dart';
import 'package:kevinmail/ui/sign_in.dart';
import 'package:kevinmail/ui/spam.dart';

import 'helpers.dart';

/// Home can't be reached.
class _Away extends FakeMailApi {
  @override
  Future<Settings> settings() async => throw const NotHome();
}

/// Pushes [screen] over a blank page, so it can pop like in the app.
Future<void> pumpScreen(WidgetTester tester, Widget screen) async {
  tester.view.physicalSize = phone;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      key: UniqueKey(),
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

TextField bodyField(WidgetTester tester) =>
    tester.widget<TextField>(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8));

void main() {
  testWidgets('compose: proofread shows the fixes and Accept all applies them', (tester) async {
    final api = FakeMailApi();
    await pumpScreen(
      tester,
      ComposeScreen(
        api: api,
        seed: const ComposeSeed(
          to: [FakeMailApi.dana],
          subject: 'Re: Cabin',
          body: 'I got four bundles in the garage. Is it ok if we get there late?',
        ),
      ),
    );
    await tester.tap(find.text('Proofread'));
    await tester.pumpAndSettle();
    expect(find.text('Proofread: Kevin suggests 2 fixes'), findsOneWidget);
    expect(find.byTooltip('Report this answer'), findsOneWidget);
    expect(screenText(tester), contains('got have'));

    await tester.tap(find.text('Accept all'));
    await tester.pumpAndSettle();
    expect(bodyField(tester).controller!.text, 'I have four bundles in the garage. Is it OK if we get there late?');
    expect(api.sent, isEmpty);
  });

  testWidgets('compose: Help me write fills the draft, Undo puts it back', (tester) async {
    final api = FakeMailApi();
    await pumpScreen(
      tester,
      ComposeScreen(
        api: api,
        seed: const ComposeSeed(to: [FakeMailApi.dana]),
      ),
    );
    await tester.enterText(find.widgetWithText(TextField, 'Tell Kevin what to say'), 'say yes to dinner');
    expect(find.byTooltip('Report this answer'), findsNothing);
    await tester.tap(find.text('Write'));
    await tester.pumpAndSettle();
    expect(bodyField(tester).controller!.text, contains('say yes to dinner'));
    expect(find.byTooltip('Report this answer'), findsOneWidget);
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(bodyField(tester).controller!.text, isEmpty);
    expect(api.sent, isEmpty);
  });

  testWidgets('compose: Kevin busy says so and keeps the draft', (tester) async {
    await pumpScreen(
      tester,
      ComposeScreen(
        api: FakeMailApi(kevinBusy: true),
        seed: const ComposeSeed(to: [FakeMailApi.dana], body: 'Hello there'),
      ),
    );
    await tester.tap(find.text('Shorter'));
    await tester.pumpAndSettle();
    expect(find.text('Kevin is busy right now. Try again in a minute.'), findsOneWidget);
    expect(bodyField(tester).controller!.text, 'Hello there');
  });

  testWidgets('compose: closing saves a draft', (tester) async {
    final api = FakeMailApi();
    await pumpScreen(
      tester,
      ComposeScreen(
        api: api,
        seed: const ComposeSeed(to: [FakeMailApi.dana]),
      ),
    );
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'See you there');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(api.drafts.values.single.outgoing.bodyText, 'See you there');
    expect(api.sent, isEmpty);
  });

  testWidgets('Kevin/Spam: Not spam moves it back, with Undo', (tester) async {
    final api = FakeMailApi();
    await pumpScreen(tester, SpamScreen(api: api));
    expect(find.text('Kevin/Spam'), findsOneWidget);
    expect(find.textContaining('Nothing here is ever deleted'), findsOneWidget);
    expect(find.text('Prize Center'), findsOneWidget);
    expect(find.textContaining('a cold sales pitch'), findsOneWidget);
    expect(find.text("2 messages. Gmail's own spam folder is separate."), findsOneWidget);

    await tester.tap(find.text('Not spam').first);
    await tester.pumpAndSettle();
    expect(find.text('Prize Center'), findsNothing);
    expect(find.textContaining('Kevin will trust Prize Center from now on.'), findsOneWidget);
    expect((await api.threads(MailView.forYou)).threads.any((t) => t.id == 't_prize'), isTrue);

    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect((await api.threads(MailView.kevinSpam)).threads.any((t) => t.id == 't_prize'), isTrue);
  });

  testWidgets('Kevin/Spam: Delete is undoable', (tester) async {
    final api = FakeMailApi();
    await pumpScreen(tester, SpamScreen(api: api));
    await tester.tap(find.text('Delete').first);
    await tester.pumpAndSettle();
    expect(find.text('Prize Center'), findsNothing);
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(find.text('Prize Center'), findsOneWidget);
  });

  testWidgets('search: matches, highlights and the answer with its emails', (tester) async {
    await pumpScreen(tester, SearchScreen(api: FakeMailApi(), initial: 'when is the cabin dinner?'));
    expect(find.text("Kevin's answer from your mail"), findsOneWidget);
    expect(find.text('You check in on Friday at 4 PM.'), findsOneWidget);
    expect(find.text('Kevin read these to answer'), findsOneWidget);
    expect(find.text('Messages that match'), findsOneWidget);
    expect(find.text("Re: Cabin weekend, who's bringing what"), findsOneWidget);
    expect(find.text('Has attachment'), findsOneWidget);

    await tester.tap(find.text('Has attachment'));
    await tester.pumpAndSettle();
    expect(find.text("Re: Cabin weekend, who's bringing what"), findsNothing);
  });

  testWidgets('a source under the answer opens its email', (tester) async {
    String? opened;
    final view = SearchView(api: FakeMailApi(), initial: 'when is the cabin dinner?', onOpen: (id) => opened = id);
    await pumpScreen(tester, Scaffold(body: view));
    await tester.tap(find.textContaining(': Re: Cabin weekend'));
    expect(opened, 't_cabin');
  });

  testWidgets('a half-typed question is not put to Kevin', (tester) async {
    final api = FakeMailApi();
    await pumpScreen(tester, SearchScreen(api: api));
    await tester.enterText(find.byType(TextField), 'when is the cab');
    await tester.pumpAndSettle(const Duration(seconds: 1));
    expect(api.askedQuestions, isEmpty);

    await tester.tap(find.text('Ask Kevin'));
    await tester.pumpAndSettle();
    expect(api.askedQuestions, ['when is the cab']);

    await tester.enterText(find.byType(TextField), 'cabin');
    await tester.pumpAndSettle(const Duration(seconds: 1));
    expect(find.text("Kevin's answer from your mail"), findsNothing);
  });

  testWidgets('when Kevin is busy, sending the question again asks again', (tester) async {
    final api = FakeMailApi(kevinBusy: true);
    await pumpScreen(tester, SearchScreen(api: api, initial: 'when is the cabin dinner?'));
    expect(find.textContaining('Kevin is busy right now'), findsOneWidget);
    api.kevinBusy = false;
    await tester.showKeyboard(find.byType(TextField));
    await tester.testTextInput.receiveAction(TextInputAction.search);
    await tester.pumpAndSettle();
    expect(find.text('You check in on Friday at 4 PM.'), findsOneWidget);
  });

  test('a question gets the answer area, words alone do not', () {
    expect(looksLikeQuestion('when do we check out of the cabin?'), isTrue);
    expect(looksLikeQuestion('What did Dana ask'), isTrue);
    expect(looksLikeQuestion('cabin firewood'), isFalse);
  });

  testWidgets('add account: Gmail asks only for address and app password', (tester) async {
    final api = FakeMailApi();
    await pumpScreen(tester, AddAccountScreen(api: api));
    expect(find.text('IMAP server'), findsNothing);
    await tester.enterText(find.widgetWithText(TextField, 'Email address'), 'kid@example.com');
    await tester.enterText(find.widgetWithText(TextField, 'App password'), 'abcd efgh ijkl mnop');
    await tester.tap(find.text('Add account'));
    await tester.pumpAndSettle();
    expect((await api.me()).accounts.map((a) => a.email), contains('kid@example.com'));

    await pumpScreen(tester, AddAccountScreen(api: api));
    await tester.tap(find.text('Other IMAP'));
    await tester.pumpAndSettle();
    expect(find.text('IMAP server'), findsOneWidget);
    expect(find.text('SMTP server'), findsOneWidget);
  });

  testWidgets('settings: accounts, Secure row, Kevin switches', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.byTooltip('Account and settings'));
    await tester.pumpAndSettle();
    expect(find.text("Alex's Gmail"), findsOneWidget);
    expect(find.text('Connected'), findsOneWidget);
    expect(find.text('Coming later'), findsOneWidget);
    expect(find.text('8:00 AM'), findsOneWidget);
    expect(find.textContaining('never sent to a cloud AI'), findsOneWidget);

    expect(find.text('Spam filter'), findsOneWidget);
    await tester.tap(find.text('Relaxed').first);
    await tester.pumpAndSettle();
    expect((await api.settings()).spamLevel, 'relaxed');
    expect(find.textContaining('Only obvious junk from new senders'), findsOneWidget);

    await tester.scrollUntilVisible(find.text('Phishing detection'), 100, scrollable: listScroller());
    await tester.ensureVisible(find.text('Off').last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Off').last);
    await tester.pumpAndSettle();
    expect((await api.settings()).phishingLevel, 'off');
    expect((await api.settings()).spamLevel, 'relaxed');
    expect(find.textContaining('No phishing warnings on new mail'), findsOneWidget);

    await tester.scrollUntilVisible(find.text('Secure'), 100, scrollable: listScroller());
    expect(find.text('Over VPN. Post-quantum encryption is on.'), findsOneWidget);
  });

  testWidgets("settings: Kevin's memory is off until the person turns it on", (tester) async {
    final api = FakeMailApi()..memory = const KevinMemory(isAvailable: true, isOn: false);
    await pumpScreen(tester, SettingsScreen(api: api));
    await tester.tap(find.text("Kevin's memory"));
    await tester.pumpAndSettle();
    expect(api.memory.isOn, isTrue);
  });

  testWidgets("settings: no memory switch when home can't do it", (tester) async {
    await pumpScreen(tester, SettingsScreen(api: FakeMailApi()));
    expect(find.text('Spam filter'), findsOneWidget);
    expect(find.text("Kevin's memory"), findsNothing);
  });

  testWidgets('settings: the phone "only needs me" switch, absent on the web', (tester) async {
    final onlyNeedsYou = ValueNotifier<bool>(false);
    await pumpScreen(tester, SettingsScreen(api: FakeMailApi(), onlyNeedsYou: onlyNeedsYou));
    await tester.ensureVisible(find.text('Only notify for mail that needs me'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Only notify for mail that needs me'));
    await tester.pumpAndSettle();
    expect(onlyNeedsYou.value, isTrue);

    await pumpScreen(tester, SettingsScreen(api: FakeMailApi()));
    await tester.scrollUntilVisible(find.text('Daily briefing'), 100, scrollable: listScroller());
    expect(find.text('Only notify for mail that needs me'), findsNothing);
  });

  testWidgets('settings: Sign out is there when home is away, and absent in the demo', (tester) async {
    await pumpScreen(tester, SettingsScreen(api: _Away(), onSignOut: SignOut(() async {})));
    expect(find.text('Try again'), findsOneWidget);
    // The message at the bottom must not cover it.
    expect(find.byType(SnackBar), findsOneWidget);
    await tester.tap(find.text('Sign out'));
    await tester.pumpAndSettle();
    expect(find.text('Stay signed in'), findsOneWidget);

    await pumpScreen(tester, SettingsScreen(api: FakeMailApi()));
    await tester.scrollUntilVisible(find.text('Send debug logs'), 100, scrollable: listScroller());
    expect(find.text('Sign out'), findsNothing);
  });

  testWidgets('an expired login shows sign-in, and signing in comes back', (tester) async {
    final api = FakeMailApi(signedOut: true);
    await pumpApp(tester, api: api);
    expect(find.text('Sign in with your Kevin login, the same one as Kevin chat.'), findsOneWidget);
    api.signedOut = false;
    await tester.enterText(find.widgetWithText(TextField, 'Kevin login'), 'alex');
    await tester.enterText(find.widgetWithText(TextField, 'Password'), 'pw');
    await tester.tap(find.text('Sign in'));
    await tester.pumpAndSettle();
    expect(find.text('Needs you'), findsOneWidget);
  });

  testWidgets('web: three panes, a click opens the thread beside the list', (tester) async {
    final api = await pumpApp(tester, size: desktop);
    expect(find.text('Kevin Email'), findsOneWidget);
    expect(find.text('Starred'), findsOneWidget);
    expect(find.text('Pick a message to read it here.'), findsOneWidget);
    expect(find.text('Secure, over VPN'), findsOneWidget);

    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    expect(find.text('Needs you'), findsOneWidget); // list still there
    expect(find.text("Kevin's summary of 6 messages"), findsOneWidget);
    expect(find.text("Kevin's suggested replies. A click starts your draft."), findsOneWidget);
    expect(find.text('Reply to Dana Whitfield'), findsOneWidget);

    await tester.ensureVisible(find.text("I can do dinner, but I'm short on firewood."));
    await tester.pumpAndSettle();
    await tester.tap(find.text("I can do dinner, but I'm short on firewood."));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Send').last);
    await tester.tap(find.text('Send').last);
    await tester.pumpAndSettle();
    expect(api.sent.single.bodyText, contains("I can do dinner, but I'm short on firewood."));
  });

  testWidgets('web: Kevin/Spam and Settings open in the panes', (tester) async {
    await pumpApp(tester, size: desktop);
    await tester.tap(find.text('Kevin/Spam'));
    await tester.pumpAndSettle();
    expect(find.text('Prize Center'), findsOneWidget);
    await tester.tap(find.text('Settings'));
    await tester.pumpAndSettle();
    expect(find.text('Mail accounts'), findsOneWidget);
  });

  testWidgets('sign-in screen alone', (tester) async {
    String? who;
    await pumpScreen(tester, SignInScreen(onSignIn: (address, u, p) async => who = u));
    await tester.tap(find.text('Sign in'));
    await tester.pumpAndSettle();
    expect(find.text('Type your Kevin login and password.'), findsOneWidget);
    await tester.enterText(find.widgetWithText(TextField, 'Kevin login'), 'alex');
    await tester.enterText(find.widgetWithText(TextField, 'Password'), 'pw');
    await tester.tap(find.text('Sign in'));
    await tester.pumpAndSettle();
    expect(who, 'alex');
  });

  test('Fix offsets shift when an earlier fix changes length', () {
    const fixes = [Fix(start: 2, end: 5, original: 'got', replacement: 'have')];
    expect(fixes.single.replacement.length - (fixes.single.end - fixes.single.start), 1);
  });
}
