// Name, signature, formatting and the quoted original, in Compose and Settings.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/compose.dart';
import 'package:kevinmail/ui/mail_html.dart';
import 'package:kevinmail/ui/sender_settings.dart';

import 'helpers.dart';

const toDana = ComposeSeed(to: [FakeMailApi.dana]);
const signature = 'Alex Rivera\n555-0100';

Finder get bodyField => find.byWidgetPredicate((widget) => widget is TextField && widget.minLines == 8);

TextEditingController bodyOf(WidgetTester tester) => tester.widget<TextField>(bodyField).controller!;

Future<FakeMailApi> signedApi() async {
  final api = FakeMailApi();
  await api.saveSender('a_gmail', name: 'Alex Rivera', signature: signature);
  return api;
}

Future<void> pumpCompose(WidgetTester tester, FakeMailApi api, ComposeSeed seed) async {
  tester.view.physicalSize = phone;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    // A new app each time, as a test can open Compose twice.
    MaterialApp(
      key: UniqueKey(),
      home: ComposeScreen(api: api, seed: seed),
    ),
  );
  await tester.pumpAndSettle();
}

Future<Outgoing> send(WidgetTester tester, FakeMailApi api) async {
  await tester.tap(find.text('Send'));
  await tester.pumpAndSettle();
  return api.sent.single;
}

Future<ComposeSeed> replyToCabin(FakeMailApi api) async {
  final thread = await api.thread('t_cabin');
  return ComposeSeed.answer(thread, thread.messages.last, AnswerKind.reply);
}

/// A server from before names, signatures and formatting.
class OlderServer extends FakeMailApi {
  @override
  Future<Me> me() async => const Me(
    userId: 'u_alex',
    name: 'Alex',
    accounts: [
      Account(
        id: 'a_gmail',
        kind: ProviderKind.gmail,
        email: 'alex@example.com',
        displayName: 'Gmail',
        status: AccountStatus.connected,
      ),
    ],
  );
}

void main() {
  testWidgets('a new email has the signature under the cursor', (tester) async {
    final api = await signedApi();
    await pumpCompose(tester, api, toDana);
    expect(bodyOf(tester).text, '\n\n$signature');
    expect(bodyOf(tester).selection.start, 0);
    await tester.enterText(bodyField, 'Hi\n\n$signature');
    expect((await send(tester, api)).bodyText, 'Hi\n\n$signature');
  });

  testWidgets('an email with only the signature is not saved', (tester) async {
    final api = await signedApi();
    await pumpCompose(tester, api, toDana);
    await tester.tap(bodyField);
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(api.drafts, isEmpty);
  });

  testWidgets('Kevin rewrites the words and leaves the signature', (tester) async {
    final api = await signedApi();
    await pumpCompose(tester, api, toDana);
    await tester.enterText(bodyField, 'I can come\n\n$signature');
    await tester.tap(find.text('Friendlier'));
    await tester.pumpAndSettle();
    expect(bodyOf(tester).text, "I can come\n\nCan't wait!\n\n$signature");
  });

  testWidgets('bold words and a list are sent as such, and come back in a draft', (tester) async {
    final api = FakeMailApi();
    await pumpCompose(tester, api, toDana);
    await tester.enterText(bodyField, 'Bring chili');
    bodyOf(tester).selection = const TextSelection(baseOffset: 6, extentOffset: 11);
    await tester.tap(find.byTooltip('Bold'));
    await tester.tap(find.byTooltip('Bulleted list'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    final draft = api.drafts.values.single;

    await pumpCompose(tester, api, ComposeSeed.draft(await api.thread('t_${draft.id}'))!);
    final sent = await send(tester, api);
    expect(sent.bodyText, '• Bring chili');
    expect([for (final format in sent.formats!) format.toJson()], [
      {'start': 8, 'end': 13, 'style': 'bold'},
    ]);
  });

  testWidgets('a reply quotes the original, folded until it is asked for', (tester) async {
    final api = FakeMailApi();
    await pumpCompose(tester, api, await replyToCabin(api));
    expect(find.textContaining('> That settles breakfast'), findsNothing);
    await tester.tap(find.byTooltip('Show quoted text'));
    await tester.pumpAndSettle();
    expect(find.textContaining('> That settles breakfast'), findsOneWidget);

    await tester.enterText(bodyField, 'Yes 👍');
    final sent = await send(tester, api);
    expect(sent.bodyText, startsWith('Yes 👍\n\nOn Dec 5, 2026 at '));
    expect(sent.bodyText, contains('Dana Whitfield <dana@example.com> wrote:\n\n> That settles'));
    expect((sent.quote!.messageId, sent.quote!.start), (sent.inReplyTo, 7));
  });

  testWidgets('the quoted text can be left out', (tester) async {
    final api = FakeMailApi();
    await pumpCompose(tester, api, await replyToCabin(api));
    await tester.enterText(bodyField, 'Yes');
    await tester.tap(find.byTooltip('Show quoted text'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Remove quoted text'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Remove quoted text'));
    await tester.pumpAndSettle();
    final sent = await send(tester, api);
    expect((sent.bodyText, sent.quote), ('Yes', null));
  });

  testWidgets('a saved reply goes on with its quote, from the newest save', (tester) async {
    final api = FakeMailApi();
    await pumpCompose(tester, api, await replyToCabin(api));
    await tester.enterText(bodyField, 'Yes');
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    final draft = api.drafts.values.single;

    await pumpCompose(tester, api, ComposeSeed.draft(await api.thread('t_${draft.id}'))!);
    expect(bodyOf(tester).text, 'Yes');
    final sent = await send(tester, api);
    expect((sent.quote!.messageId, sent.bodyText), (draft.id, draft.outgoing.bodyText));
  });

  testWidgets('with an older server there is no formatting, and the quote goes as text', (tester) async {
    final api = OlderServer();
    await pumpCompose(tester, api, await replyToCabin(api));
    expect(find.byTooltip('Bold'), findsNothing);
    await tester.enterText(bodyField, 'Yes');
    expect((await send(tester, api)).bodyText, contains('> That settles'));
  });

  testWidgets('Settings changes the name and the signature', (tester) async {
    final api = FakeMailApi();
    final account = (await api.me()).accounts.first;
    await tester.pumpWidget(
      MaterialApp(
        home: SenderScreen(api: api, account: account),
      ),
    );
    await tester.enterText(find.widgetWithText(TextField, 'Your name'), 'Alex Rivera');
    await tester.enterText(find.widgetWithText(TextField, 'Signature'), '$signature\n');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    final saved = (await api.me()).accounts.first;
    expect((saved.senderName, saved.signature), ('Alex Rivera', signature));
  });

  test('a page folds what it quotes', () {
    const mail = '<div>Yes</div><div class="gmail_quote"><blockquote class="gmail_quote">Old</blockquote></div>';
    expect(hasQuote(mail), isTrue);
    expect(mailPage(mail, foldsQuote: true), contains('blockquote.gmail_quote{display:none;}'));
    expect(mailPage(mail), isNot(contains('display:none')));
    expect(hasQuote('<div>---------- Forwarded message</div>'), isFalse);
  });
}
