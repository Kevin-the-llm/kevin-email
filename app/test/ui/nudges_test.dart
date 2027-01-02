import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/compose.dart';

import 'helpers.dart';

/// The demo mail, plus one question to Sam that got no answer.
class _WithNudge extends FakeMailApi {
  _WithNudge() {
    openNudges.add(
      Nudge(
        messageId: 'm_sent',
        threadId: 't_fence',
        subject: 'Fence repair',
        to: const [FakeMailApi.sam],
        sentAt: DateTime.utc(2026, 11, 30, 15),
        why: 'You asked Sam for a price',
        text: 'Any news on the fence?',
      ),
    );
  }

  /// A reply from Sam that arrived after the list was read.
  Message? answer;

  @override
  Future<Thread> thread(String threadId, {bool trash = false}) async {
    if (threadId != 't_fence') return super.thread(threadId);
    final question = _message('m_sent', from: FakeMailApi.me_, to: FakeMailApi.sam, labels: const ['sent']);
    return Thread(
      id: 't_fence',
      accountId: 'a_gmail',
      subject: 'Fence repair',
      labels: const ['sent'],
      messages: [question, ?answer],
    );
  }
}

Message _message(String id, {required Address from, required Address to, required List<String> labels}) => Message(
  id: id,
  threadId: 't_fence',
  accountId: 'a_gmail',
  from: from,
  to: [to],
  cc: const [],
  date: DateTime.utc(2026, 11, 30, 15),
  subject: 'Fence repair',
  bodyText: 'What would the fence cost?',
  links: const [],
  attachments: const [],
  seen: true,
  starred: false,
  labels: labels,
  kevin: const KevinMark(verdict: Verdict.ok),
);

Future<void> _tapOnCard(WidgetTester tester, String label) async {
  await tester.scrollUntilVisible(find.text(label), 200, scrollable: listScroller());
  await tester.ensureVisible(find.text(label));
  await tester.pumpAndSettle();
  await tester.tap(find.text(label));
  await tester.pumpAndSettle();
}

void main() {
  for (final (name, size) in [('phone', phone), ('web', desktop)]) {
    testWidgets('on the $name, a follow-up opens in Compose and is not sent', (tester) async {
      final api = _WithNudge();
      await pumpApp(tester, api: api, size: size);
      await _tapOnCard(tester, 'Write follow-up');
      final compose = tester.widget<ComposeEditor>(find.byType(ComposeEditor));
      expect(compose.seed.to.single.email, 'sam@example.com');
      expect(compose.seed.inReplyTo, 'm_sent');
      expect(find.textContaining('Hi Sam,\n\nAny news on the fence?\n\nAlex'), findsOneWidget);
      expect(api.sent, isEmpty);
    });
  }

  testWidgets('Dismiss takes the nudge away', (tester) async {
    final api = _WithNudge();
    await pumpApp(tester, api: api);
    await _tapOnCard(tester, 'Dismiss');
    expect(find.text('No answer yet'), findsNothing);
    expect(api.openNudges, isEmpty);
  });

  testWidgets('an answer that just came in is shown instead', (tester) async {
    final api = _WithNudge();
    await pumpApp(tester, api: api);
    api.answer = _message('m_answer', from: FakeMailApi.sam, to: FakeMailApi.me_, labels: const ['inbox']);
    await _tapOnCard(tester, 'Write follow-up');
    expect(find.byType(ComposeEditor), findsNothing);
    expect(find.text('There is an answer already.'), findsOneWidget);
  });

  testWidgets('nudges are only in For you', (tester) async {
    await pumpApp(tester, api: _WithNudge());
    await tester.tap(find.widgetWithText(TextButton, 'Inbox'));
    await tester.pumpAndSettle();
    expect(find.text('No answer yet'), findsNothing);
  });

  testWidgets('the switch in Settings turns them off', (tester) async {
    final api = _WithNudge();
    await pumpApp(tester, api: api);
    await tester.tap(find.byTooltip('Account and settings'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Nudges'), 200, scrollable: listScroller());
    await tester.ensureVisible(find.text('Nudges'));
    await tester.pumpAndSettle();
    final row = find.ancestor(of: find.text('Nudges'), matching: find.byType(Row)).first;
    await tester.tap(find.descendant(of: row, matching: find.byType(Switch)));
    await tester.pumpAndSettle();
    expect((await api.settings()).nudges, isFalse);
  });
}
