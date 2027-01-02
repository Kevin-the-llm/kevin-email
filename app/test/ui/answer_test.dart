// Reply, Reply all and Forward: who each goes to and what it carries.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/compose.dart';

import 'helpers.dart';

const bill = Attachment(id: 'att1', filename: 'bill.pdf', contentType: 'application/pdf', size: 2048);
const lee = Address(name: 'Lee Park', email: 'lee@example.com');

Message message({
  Address from = FakeMailApi.dana,
  List<Address> to = const [FakeMailApi.me_, FakeMailApi.sam],
  List<Address> cc = const [lee],
  String label = 'inbox',
  String body = 'See you there.',
  List<Attachment> attachments = const [],
}) => Message(
  id: 'm1',
  threadId: 't1',
  accountId: 'a_gmail',
  from: from,
  to: to,
  cc: cc,
  date: DateTime(2026, 12, 5, 9, 30),
  subject: 'Trip',
  bodyText: body,
  links: const [],
  seen: true,
  starred: false,
  labels: [label],
  kevin: const KevinMark(verdict: Verdict.none),
  attachments: attachments,
);

ComposeSeed answer(Message message, AnswerKind kind) => ComposeSeed.answer(
  Thread(id: 't1', accountId: 'a_gmail', subject: 'Trip', labels: const [], messages: [message]),
  message,
  kind,
);

List<String> emails(List<Address> addresses) => [for (final address in addresses) address.email];

Future<void> tapVisible(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pumpAndSettle();
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

Future<FakeMailApi> openCabin(WidgetTester tester, {Size size = phone}) async {
  final api = await pumpApp(tester, size: size);
  await tester.tap(find.textContaining('Dana Whitfield'));
  await tester.pumpAndSettle();
  return api;
}

Future<FakeMailApi> pumpCompose(WidgetTester tester, ComposeSeed seed, {FakeMailApi? fake}) async {
  final api = fake ?? FakeMailApi();
  tester.view.physicalSize = phone;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      home: ComposeScreen(api: api, seed: seed),
    ),
  );
  await tester.pumpAndSettle();
  return api;
}

Finder get bodyField => find.byWidgetPredicate((widget) => widget is TextField && widget.minLines == 8);

/// Gives every save a new id, as the server does.
class NewIdOnSave extends FakeMailApi {
  Outgoing? saved;

  @override
  Future<Draft> saveDraft(Outgoing outgoing, {String? draftId}) async {
    saved = outgoing;
    return Draft(id: 'm2', outgoing: outgoing, savedAt: DateTime.utc(2026, 12, 5));
  }
}

void main() {
  test('Reply goes to the sender, Reply all keeps To and Cc apart', () {
    final reply = answer(message(), AnswerKind.reply);
    expect(emails(reply.to), ['dana@example.com']);
    expect(reply.cc, isEmpty);

    final replyAll = answer(message(cc: const [lee, FakeMailApi.sam]), AnswerKind.replyAll);
    expect(emails(replyAll.to), ['dana@example.com', 'alex@example.com', 'sam@example.com']);
    expect(emails(replyAll.cc), ['lee@example.com']);
    expect(replyAll.inReplyTo, 'm1');
  });

  test('answering your own sent mail goes to the people it was sent to', () {
    final sent = message(from: FakeMailApi.me_, to: const [FakeMailApi.sam], label: 'sent');
    expect(emails(answer(sent, AnswerKind.reply).to), ['sam@example.com']);
  });

  testWidgets('Reply all leaves the person out and sends Cc as Cc', (tester) async {
    final api = await pumpCompose(tester, answer(message(), AnswerKind.replyAll));
    expect(find.text('Cc'), findsOneWidget);
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(emails(api.sent.single.to), ['dana@example.com', 'sam@example.com']);
    expect(emails(api.sent.single.cc), ['lee@example.com']);
  });

  testWidgets('Forward carries the message and its files, under what you write', (tester) async {
    final api = await pumpCompose(tester, answer(message(attachments: const [bill]), AnswerKind.forward));
    expect(find.text('Forward'), findsOneWidget);
    expect(find.text('bill.pdf'), findsOneWidget);
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent, isEmpty, reason: 'nobody to send it to yet');

    await tester.enterText(find.widgetWithText(TextField, 'Add someone'), 'pat@example.com');
    await tester.enterText(bodyField, 'FYI');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    final sent = api.sent.single;
    expect((sent.subject, sent.forwardOf, sent.inReplyTo), ('Fwd: Trip', 'm1', null));
    expect(emails(sent.to), ['pat@example.com']);
    expect(
      sent.bodyText,
      'FYI\n\n'
      '---------- Forwarded message ---------\n'
      'From: Dana Whitfield <dana@example.com>\n'
      'Date: Dec 5, 2026 at 9:30 AM\n'
      'Subject: Trip\n'
      'To: ${FakeMailApi.me_.name} <alex@example.com>, Sam Okafor <sam@example.com>\n'
      'Cc: Lee Park <lee@example.com>\n\n'
      'See you there.',
    );
  });

  testWidgets('a saved forward goes on with its files, from the newest save', (tester) async {
    final forwarded = answer(message(), AnswerKind.forward).quotedText;
    final draft = message(from: FakeMailApi.me_, label: 'drafts', body: 'FYI\n\n$forwarded', attachments: const [bill]);
    final seed = ComposeSeed.draft(
      Thread(id: 't1', accountId: 'a_gmail', subject: 'Trip', labels: const [], messages: [draft]),
    )!;
    expect((seed.body, seed.quotedText, seed.forwardOf), ('FYI', forwarded, 'm1'));

    final api = NewIdOnSave();
    await pumpCompose(tester, seed, fake: api);
    await tester.enterText(bodyField, 'FYI, Lee');
    final editor = tester.state<ComposeEditorState>(find.byType(ComposeEditor));
    await editor.saveIfDirty();
    await tester.pumpAndSettle();
    expect(api.saved!.bodyText, 'FYI, Lee\n\n$forwarded');
    expect(api.saved!.forwardOf, 'm1');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect((api.sent.single.forwardOf, api.sent.single.draftId), ('m2', 'm2'));
  });

  test('a draft that quotes a forward stays one text', () {
    const quoted = 'Thanks!\n\nOn Dec 5 Dana wrote:\n> ---------- Forwarded message ---------\n> From: Lee';
    final draft = message(from: FakeMailApi.me_, label: 'drafts', body: quoted);
    final seed = ComposeSeed.draft(
      Thread(id: 't1', accountId: 'a_gmail', subject: 'Trip', labels: const [], messages: [draft]),
    )!;
    expect((seed.body, seed.quotedText), (quoted, ''));
  });

  testWidgets('phone: Reply all and Forward are under the last message', (tester) async {
    final api = await openCabin(tester);
    await tester.scrollUntilVisible(find.text('Reply all'), 100, scrollable: listScroller());
    await tapVisible(tester, find.text('Reply all'));
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(emails(api.sent.single.to), ['dana@example.com', 'sam@example.com']);

    await tapVisible(tester, find.text('Forward'));
    expect(find.textContaining('Forwarded message'), findsOneWidget);
  });

  testWidgets('phone: an earlier message can be forwarded from its menu', (tester) async {
    await openCabin(tester);
    await tapVisible(tester, find.text('5 earlier messages'));
    await tapVisible(tester, find.byTooltip('Show the whole message').first);
    await tapVisible(tester, find.byTooltip('Reply or forward').first);
    await tester.tap(find.text('Forward').last);
    await tester.pumpAndSettle();
    expect(find.textContaining('Earlier message 1 about the cabin.'), findsOneWidget);
  });

  testWidgets('web: Reply all switches the inline box and keeps the words', (tester) async {
    final api = await openCabin(tester, size: desktop);
    expect(find.text('Reply to Dana Whitfield'), findsOneWidget);
    final inlineField = find.byWidgetPredicate((widget) => widget is TextField && widget.minLines == 3);
    await tester.ensureVisible(inlineField);
    await tester.enterText(inlineField, 'Count me in');
    await tapVisible(tester, find.text('Reply all'));
    expect(find.text('Reply to Dana and Sam'), findsOneWidget);
    await tapVisible(tester, find.text('Send').last);
    expect(emails(api.sent.single.to), ['dana@example.com', 'sam@example.com']);
    expect(api.sent.single.bodyText, startsWith('Count me in\n\nOn Dec '));
  });

  testWidgets('web: Forward opens Compose and saves the inline reply', (tester) async {
    final api = await openCabin(tester, size: desktop);
    final inlineField = find.byWidgetPredicate((widget) => widget is TextField && widget.minLines == 3);
    await tester.ensureVisible(inlineField);
    await tester.enterText(inlineField, 'Count me in');
    await tapVisible(tester, find.text('Forward'));
    expect(api.drafts.values.single.outgoing.bodyText, startsWith('Count me in\n\nOn Dec '));
    expect(find.textContaining('Forwarded message'), findsOneWidget);
  });
}
