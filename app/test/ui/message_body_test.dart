import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/look.dart';
import 'package:kevinmail/ui/message_body.dart';

const newsletter = '<p>Winter sale</p>'
    '<img data-remote-src="https://news.example.com/top.png" />'
    '<img src="cid:att2" />'
    '<img data-remote-src="https://news.example.com/track.gif" />';

Message mail({Verdict verdict = Verdict.ok, bool showImages = false, bool verified = true}) => Message(
      id: 'm_news',
      threadId: 't_news',
      accountId: 'a_gmail',
      from: const Address(name: 'Dana Whitfield', email: 'dana@example.com'),
      to: const [Address(name: 'Alex', email: 'alex@example.com')],
      cc: const [],
      date: DateTime.utc(2026, 12, 5, 15),
      subject: 'Winter sale',
      bodyText: 'Winter sale',
      bodyHtml: newsletter,
      remoteImages: 2,
      showImages: showImages,
      senderVerified: verified,
      links: const [],
      attachments: const [],
      seen: false,
      starred: false,
      labels: const ['INBOX'],
      kevin: KevinMark(verdict: verdict),
    );

/// A home server that can't get any picture.
class NoPicturesApi extends FakeMailApi {
  @override
  Future<MailImage> messageImage(String messageId, int index) async => throw const MailRefused('no');
}

Future<void> pumpBody(WidgetTester tester, FakeMailApi api, Message message) async {
  await tester.pumpWidget(MaterialApp(
    theme: mailTheme(),
    home: Scaffold(body: SingleChildScrollView(child: MessageBody(api: api, message: message))),
  ));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('remote pictures wait for a tap; inline ones load at once', (tester) async {
    final api = FakeMailApi();
    await pumpBody(tester, api, mail());
    expect(api.imagesAsked, ['m_news/1']);
    expect(find.textContaining("2 pictures are hidden"), findsOneWidget);

    await tester.tap(find.text('Show images'));
    await tester.pumpAndSettle();
    expect(api.imagesAsked, unorderedEquals(['m_news/1', 'm_news/0', 'm_news/2']));
    expect(find.text('Pictures shown through your home server.'), findsOneWidget);

    await tester.tap(find.text('Always show from Dana'));
    await tester.pumpAndSettle();
    expect(api.imageSenders, {'m_news'});
    expect(find.text('Pictures from this sender always show.'), findsOneWidget);

    await tester.tap(find.text('Stop'));
    await tester.pumpAndSettle();
    expect(api.imageSenders, isEmpty);
  });

  testWidgets('a sender set to always show loads every picture without a tap', (tester) async {
    final api = FakeMailApi();
    await pumpBody(tester, api, mail(showImages: true));
    expect(api.imagesAsked.length, 3);
    expect(find.text('Show images'), findsNothing);
    expect(find.text('Pictures from this sender always show.'), findsOneWidget);
  });

  testWidgets('spam warns before pictures and never offers always', (tester) async {
    final api = FakeMailApi();
    await pumpBody(tester, api, mail(verdict: Verdict.spam));
    expect(find.textContaining('Kevin thinks this is spam'), findsOneWidget);
    await tester.tap(find.text('Show images'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Always show'), findsNothing);
  });

  testWidgets('an unproven sender gets no always', (tester) async {
    final api = FakeMailApi();
    await pumpBody(tester, api, mail(verified: false));
    await tester.tap(find.text('Show images'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Always show'), findsNothing);
  });

  testWidgets('pictures that fail say so, even for an always-show sender', (tester) async {
    await pumpBody(tester, NoPicturesApi(), mail(showImages: true));
    expect(find.text("Some pictures couldn't be loaded."), findsOneWidget);
    expect(find.text('Stop'), findsOneWidget);
  });
}
