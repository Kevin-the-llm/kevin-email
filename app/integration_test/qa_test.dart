// The QA test: the real app on a test phone, against a throwaway Kevin and a
// throwaway mail server that holds the mail in shared/fixtures/mail. The home
// server runs it for every pull request (kt-qa.sh in ai-home-server-infra),
// which passes the one-run logins as --dart-define values.
//
// The steps are one test, in the order a person does them, because each
// needs the ones before it.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:kevinmail/main.dart' as app;

const _server = String.fromEnvironment('QA_KEVIN');
const _email = String.fromEnvironment('QA_KEVIN_EMAIL');
const _password = String.fromEnvironment('QA_KEVIN_PASSWORD');
const _mailbox = String.fromEnvironment('QA_MAILBOX');
const _mailboxPassword = String.fromEnvironment('QA_MAILBOX_PASSWORD');
const _mailServer = String.fromEnvironment('QA_MAIL_SERVER');

// From shared/fixtures/mail/plain.eml.
const _plainSubject = "Re: Cabin weekend, who's bringing what";
const _plainWords = 'Your chili was a hit last year';

/// The words on the screen, so a failed run says where it stopped.
String _wordsOnScreen() {
  final words = <String>[];
  for (final element in find.byWidgetPredicate((_) => true).evaluate()) {
    final widget = element.widget;
    if (widget is Text && widget.data != null) words.add(widget.data!);
    if (widget is SelectableText && widget.data != null) {
      words.add(widget.data!);
    }
  }
  return words.join(' | ');
}

/// Lets the app run for [time]. Another app's screen on top stops this app's
/// drawing, and then a plain pump waits until the whole test times out.
Future<void> _pump(WidgetTester tester, Duration time) async {
  await tester
      .pump(time)
      .timeout(
        const Duration(seconds: 30),
        onTimeout: () => fail(
          'The app stopped drawing. Is another screen on top of it? '
          'It showed: ${_wordsOnScreen()}',
        ),
      );
}

/// Waits until [finder] finds something, and fails with its name if it
/// never does. Not pumpAndSettle, which fails while a spinner turns.
Future<void> _waitFor(WidgetTester tester, Finder finder, {Duration timeout = const Duration(seconds: 60)}) async {
  final deadline = DateTime.now().add(timeout);
  while (finder.evaluate().isEmpty) {
    if (DateTime.now().isAfter(deadline)) {
      fail(
        'Not on the screen after ${timeout.inSeconds} seconds: $finder. '
        'It shows: ${_wordsOnScreen()}',
      );
    }
    await _pump(tester, const Duration(milliseconds: 200));
  }
}

/// Waits until [finder] finds nothing any more, and fails if it still does.
/// Longer than the app's own 60 seconds for adding a mailbox, so that its
/// error is on the screen by then.
Future<void> _waitUntilGone(WidgetTester tester, Finder finder) async {
  final deadline = DateTime.now().add(const Duration(seconds: 90));
  while (finder.evaluate().isNotEmpty) {
    if (DateTime.now().isAfter(deadline)) {
      fail(
        'Still on the screen after 90 seconds: $finder. '
        'It shows: ${_wordsOnScreen()}',
      );
    }
    await _pump(tester, const Duration(milliseconds: 200));
  }
}

/// Taps [finder] once it shows and stays there. A list that moves, such as
/// when the keyboard opens, can take it off the screen again.
Future<void> _tapWhenShown(WidgetTester tester, Finder finder) async {
  do {
    await _waitFor(tester, finder);
    await tester.ensureVisible(finder.first);
    await _pump(tester, const Duration(milliseconds: 500));
  } while (finder.evaluate().isEmpty);
  await tester.tap(finder.first);
  await _pump(tester, const Duration(milliseconds: 500));
}

/// Closes the keyboard. While it is open, the list scrolls back to the box
/// that was typed in.
Future<void> _closeKeyboard(WidgetTester tester) async {
  FocusManager.instance.primaryFocus?.unfocus();
  await _pump(tester, const Duration(seconds: 1));
}

Future<void> _typeIn(WidgetTester tester, String label, String words) async {
  final field = find.widgetWithText(TextField, label);
  await _waitFor(tester, field);
  await tester.ensureVisible(field.first);
  await tester.enterText(field.first, words);
}

/// Signs in, trusting the QA certificate authority that kt-qa.sh added to
/// the phone.
Future<void> _signIn(WidgetTester tester) async {
  await _tapWhenShown(tester, find.widgetWithText(SwitchListTile, 'Trust certificates installed on this phone'));
  await _waitFor(tester, find.textContaining('Kevin Email trusts only:'));
  await _typeIn(tester, "Kevin's address", _server);
  await _typeIn(tester, 'Kevin login', _email);
  await _typeIn(tester, 'Password', _password);
  await _tapWhenShown(tester, find.text('Sign in'));
  await _waitFor(tester, find.byTooltip('Open menu'));
}

Future<void> _addMailbox(WidgetTester tester) async {
  await _tapWhenShown(tester, find.byTooltip('Open menu'));
  final settings = find.widgetWithText(ListTile, 'Settings');
  await _tapWhenShown(tester, settings);
  await _tapWhenShown(tester, find.text('Add Gmail or another IMAP account'));
  await _tapWhenShown(tester, find.text('Other IMAP'));
  await _typeIn(tester, 'Email address', _mailbox);
  await _typeIn(tester, 'App password', _mailboxPassword);
  await _typeIn(tester, 'IMAP server', _mailServer);
  await _typeIn(tester, 'SMTP server', _mailServer);
  await _closeKeyboard(tester);
  await tester.scrollUntilVisible(find.text('Add account'), 200, scrollable: find.byType(Scrollable).first);
  await _tapWhenShown(tester, find.text('Add account'));
  // The add screen closes only after the mail server took the login. Its own
  // box also holds the address, so wait for it to go before looking.
  await _waitUntilGone(tester, find.text('Add an account'));
  await _waitFor(tester, find.textContaining(_mailbox));
  await tester.binding.handlePopRoute();
  await _waitFor(tester, find.byTooltip('Open menu'));
}

/// The mail service fetches the mailbox in the background, so look at the
/// Inbox again and again until the mail is there.
Future<void> _waitForMail(WidgetTester tester) async {
  final mail = find.text(_plainSubject);
  for (var look = 0; look < 12; look++) {
    await _tapWhenShown(tester, find.text('Unread'));
    await _tapWhenShown(tester, find.text('Inbox'));
    await _pump(tester, const Duration(seconds: 5));
    if (mail.evaluate().isNotEmpty) return;
  }
  fail('The test mail did not reach the Inbox in a minute. It shows: ${_wordsOnScreen()}');
}

Future<void> _readMail(WidgetTester tester) async {
  await _tapWhenShown(tester, find.text(_plainSubject));
  await _waitFor(tester, find.textContaining(_plainWords, findRichText: true));
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('sign in, add a mailbox and read a mail', (tester) async {
    expect(_mailbox, isNotEmpty, reason: 'Run this with kt-qa.sh');
    await app.main();
    await _signIn(tester);
    await _addMailbox(tester);
    await _waitForMail(tester);
    await _readMail(tester);
  }, timeout: const Timeout(Duration(minutes: 10)));
}
