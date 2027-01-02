// The Track package and Unsubscribe buttons in the list.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/data/mail_api.dart';

import 'helpers.dart';

/// An inbox with one email, from a shop, with [action] as its button.
class _OneEmail extends FakeMailApi {
  _OneEmail(this.action);
  final QuickAction action;

  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async => ThreadPage(
    threads: [
      ThreadSummary(
        id: 't_shop',
        accountId: 'a_gmail',
        subject: 'Your order',
        participants: const [Address(email: 'hello@shop.example')],
        snippet: '',
        lastDate: DateTime.utc(2026, 12, 5),
        unread: false,
        starred: false,
        hasAttachment: false,
        messageCount: 1,
        labels: const ['inbox'],
        kevin: const KevinMark(verdict: Verdict.ok),
        quickAction: action,
      ),
    ],
  );
}

class _OlderHome extends _OneEmail {
  _OlderHome(super.action);

  @override
  Future<String?> unsubscribe(String accountId, String email) async => throw const NotBuiltYet();
}

void main() {
  const warning = "That isn't the sender's site";

  Future<void> tapButton(WidgetTester tester, QuickAction action) async {
    await pumpApp(tester, api: _OneEmail(action));
    await tester.tap(find.text(action.label));
    await tester.pumpAndSettle();
  }

  testWidgets("a carrier's page opens without a warning", (tester) async {
    await tapButton(
      tester,
      const QuickAction(kind: 'track_package', label: 'Track package', url: 'https://www.ups.com/track?tracknum=1'),
    );
    expect(find.text('www.ups.com'), findsOneWidget);
    expect(screenText(tester), isNot(contains(warning)));
  });

  const unsubscribe = QuickAction(kind: 'unsubscribe', label: 'Unsubscribe', url: 'https://lists.example.net/off');

  Future<void> unsubscribeAndConfirm(WidgetTester tester, _OneEmail api) async {
    await pumpApp(tester, api: api);
    await tester.tap(find.text('Unsubscribe'));
    await tester.pumpAndSettle();
    expect(api.unsubscribed, isEmpty);
    await tester.tap(find.widgetWithText(FilledButton, 'Unsubscribe'));
    await tester.pumpAndSettle();
  }

  testWidgets('Unsubscribe has home ask the sender, after a question', (tester) async {
    final api = _OneEmail(unsubscribe);
    await unsubscribeAndConfirm(tester, api);
    expect(api.unsubscribed.keys, ['hello@shop.example']);
    expect(find.text('Unsubscribed from hello@shop.example'), findsOneWidget);
  });

  testWidgets("an unsubscribe page on another site is pointed out", (tester) async {
    final api = _OneEmail(unsubscribe);
    api.unsubscribePages['hello@shop.example'] = 'https://lists.example.net/off';
    await unsubscribeAndConfirm(tester, api);
    expect(find.text('lists.example.net'), findsOneWidget);
    expect(screenText(tester), contains(warning));
  });

  testWidgets('an older home server leaves the page to the person', (tester) async {
    await unsubscribeAndConfirm(tester, _OlderHome(unsubscribe));
    expect(find.text('lists.example.net'), findsOneWidget);
  });
}
