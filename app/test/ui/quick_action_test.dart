// The Track package and Unsubscribe buttons in the list.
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

  testWidgets("an unsubscribe page on another site is pointed out", (tester) async {
    await tapButton(
      tester,
      const QuickAction(kind: 'unsubscribe', label: 'Unsubscribe', url: 'https://lists.example.net/off'),
    );
    expect(find.text('lists.example.net'), findsOneWidget);
    expect(screenText(tester), contains(warning));
  });
}
