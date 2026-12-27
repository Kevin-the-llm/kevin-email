// Going on with a saved draft.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/compose.dart';
import 'package:kevinmail/ui/inbox.dart';

import 'helpers.dart';

void main() {
  /// Opens the one saved draft from the Drafts list.
  Future<FakeMailApi> openDraft(WidgetTester tester, {Size size = phone}) async {
    final api = FakeMailApi();
    await api.saveDraft(
      const Outgoing(accountId: 'a_gmail', to: [FakeMailApi.dana, FakeMailApi.me_], subject: 'Trip', bodyText: 'Half a'),
    );
    await pumpApp(tester, api: api, size: size);
    if (size == phone) {
      await tester.tap(find.byTooltip('Open menu'));
      await tester.pumpAndSettle();
    }
    await tester.tap(find.text('Drafts'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(ThreadRow));
    await tester.pumpAndSettle();
    return api;
  }

  for (final size in [phone, desktop]) {
    testWidgets('a saved draft opens for writing, and sending it empties Drafts, $size', (tester) async {
      final api = await openDraft(tester, size: size);
      await tester.enterText(find.widgetWithText(TextField, 'Half a'), 'Half a plan is enough');
      await tester.tap(find.text('Send'));
      await tester.pumpAndSettle();
      expect(api.sent.single.bodyText, 'Half a plan is enough');
      expect(api.sent.single.to.map((a) => a.email), ['dana@example.com', 'alex@example.com']);
      expect(api.drafts, isEmpty);
      expect(find.text('Nothing in Drafts.'), findsOneWidget);
    });
  }

  testWidgets('closing a changed draft replaces it, and Delete draft removes it', (tester) async {
    final api = await openDraft(tester);
    await tester.enterText(find.widgetWithText(TextField, 'Half a'), 'Half a plan');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(api.drafts.values.single.outgoing.bodyText, 'Half a plan');

    await tester.tap(find.byType(ThreadRow));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Delete draft'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Keep it'));
    await tester.pumpAndSettle();
    expect(api.drafts, isNotEmpty);
    await tester.tap(find.byTooltip('Delete draft'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete'));
    await tester.pumpAndSettle();
    expect(api.drafts, isEmpty);
    expect(find.text('Nothing in Drafts.'), findsOneWidget);
  });

  test('a draft goes on as a reply, and one with attachments keeps them', () {
    Message message(String id, String label, {List<Attachment> attachments = const []}) => Message(
      id: id,
      threadId: 't',
      accountId: 'a_gmail',
      from: FakeMailApi.dana,
      to: const [FakeMailApi.sam],
      cc: const [],
      date: DateTime.utc(2026),
      subject: 'Trip',
      bodyText: 'Hi',
      links: const [],
      seen: true,
      starred: false,
      labels: [label],
      kevin: const KevinMark(verdict: Verdict.none),
      attachments: attachments,
    );
    Thread thread(List<Message> messages) =>
        Thread(id: 't', accountId: 'a_gmail', subject: 'Trip', labels: const [], messages: messages);

    final savedTwice = [message('m1', 'inbox'), message('m2', 'trash'), message('m3', 'drafts')];
    final seed = ComposeSeed.draft(thread(savedTwice))!;
    expect((seed.draftId, seed.inReplyTo, seed.threadId), ('m3', 'm1', 't'));
    expect(ComposeSeed.draft(thread([message('m1', 'inbox')])), isNull);
    const file = Attachment(id: 'f', filename: 'a.pdf', contentType: 'application/pdf', size: 1);
    final withFile = ComposeSeed.draft(thread([message('m2', 'drafts', attachments: [file])]))!;
    expect(withFile.forwardOf, 'm2');
    expect(withFile.attachments, [file]);
  });
}
