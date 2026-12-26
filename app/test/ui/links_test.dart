import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/platform/link_opener.dart';
import 'package:kevinmail/ui/compose.dart';
import 'package:kevinmail/ui/links.dart';
import 'package:kevinmail/ui/look.dart';
import 'package:kevinmail/ui/thread.dart';

const shopLink = 'https://shop.example.com/sale?id=7';

Message mail({String text = 'See $shopLink.', Verdict verdict = Verdict.ok, List<Link> links = const []}) => Message(
      id: 'm_sale',
      threadId: 't_sale',
      accountId: 'a_gmail',
      from: const Address(name: 'Dana', email: 'dana@example.com'),
      to: const [Address(name: 'Alex', email: 'alex@example.com')],
      cc: const [],
      date: DateTime.utc(2026, 12, 5, 15),
      subject: 'Sale',
      bodyText: text,
      links: links,
      attachments: const [],
      seen: true,
      starred: false,
      labels: const ['INBOX'],
      kevin: KevinMark(verdict: verdict),
    );

void main() {
  late List<Uri> opened;
  late bool canOpen;
  final realOpen = openInBrowser;

  setUp(() {
    opened = [];
    canOpen = true;
    openInBrowser = (address) async {
      opened.add(address);
      return canOpen;
    };
  });
  tearDown(() => openInBrowser = realOpen);

  /// A button that acts as a tap on the link [address] in [message].
  Future<void> tapLink(WidgetTester tester, Message message, String address) async {
    await tester.pumpWidget(MaterialApp(
      theme: mailTheme(),
      home: Scaffold(
        body: Builder(
          builder: (context) => TextButton(
            onPressed: () => openMailLink(context, FakeMailApi(), message, address),
            child: const Text('the link'),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('the link'));
    await tester.pumpAndSettle();
  }

  testWidgets('a link shows its real address, then opens', (tester) async {
    await tapLink(tester, mail(), shopLink);
    expect(find.text('shop.example.com'), findsOneWidget);
    expect(find.text(shopLink), findsOneWidget);
    expect(opened, isEmpty);

    await tester.tap(find.text('Open link'));
    await tester.pumpAndSettle();
    expect(opened.single.toString(), shopLink);
  });

  testWidgets('Cancel opens nothing', (tester) async {
    await tapLink(tester, mail(), shopLink);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(opened, isEmpty);
  });

  testWidgets('a phone with no browser says so', (tester) async {
    canOpen = false;
    await tapLink(tester, mail(), shopLink);
    await tester.tap(find.text('Open link'));
    await tester.pumpAndSettle();
    expect(find.text('No app could open this link.'), findsOneWidget);
  });

  testWidgets('a name before an @ in the address is not shown as the site', (tester) async {
    await tapLink(tester, mail(), 'https://bank.example@evil.example/');
    expect(find.text('evil.example'), findsOneWidget);
  });

  testWidgets('an http link opens with a warning', (tester) async {
    await tapLink(tester, mail(), 'http://shop.example.com/');
    expect(find.textContaining("isn't secure"), findsOneWidget);
    expect(find.text('Open link'), findsOneWidget);
  });

  testWidgets('a link whose words name another site warns', (tester) async {
    const lying = Link(text: 'bank.example', href: 'https://evil.example', host: 'evil.example', mismatch: true);
    // The mail view adds the "/".
    await tapLink(tester, mail(links: const [lying]), 'https://evil.example/');
    expect(find.textContaining('name a different site'), findsOneWidget);
  });

  testWidgets('a link in spam warns', (tester) async {
    await tapLink(tester, mail(verdict: Verdict.spam), shopLink);
    expect(find.text('Kevin thinks this mail is spam.'), findsOneWidget);
  });

  testWidgets('other kinds of address do nothing', (tester) async {
    for (final address in ['javascript:alert(1)', 'intent://x#Intent;end', 'file:///etc/hosts', '#top']) {
      await tapLink(tester, mail(), address);
      expect(find.byType(AlertDialog), findsNothing, reason: address);
    }
    expect(opened, isEmpty);
  });

  testWidgets('an email address starts a new mail', (tester) async {
    await tapLink(tester, mail(), 'mailto:help@example.com?subject=My%20order');
    final screen = tester.widget<ComposeScreen>(find.byType(ComposeScreen));
    expect(screen.seed.to.single.email, 'help@example.com');
    expect(screen.seed.subject, 'My order');
  });

  test('mailto links keep a plus sign and survive bad escapes', () {
    final seed = mailtoSeed('mailto:a+b@example.com,c@example.com?body=1+1')!;
    expect(seed.to.map((address) => address.email), ['a+b@example.com', 'c@example.com']);
    expect(seed.body, '1+1');
    expect(mailtoSeed('mailto:a@example.com?subject=%FF'), isNull);
    expect(mailtoSeed(shopLink), isNull);
  });

  testWidgets('a web address in a plain-text mail can be tapped', (tester) async {
    await tester.pumpWidget(MaterialApp(
      theme: mailTheme(),
      home: Scaffold(body: MessageCard(message: mail(), api: FakeMailApi())),
    ));
    final body = tester.widget<SelectableText>(find.byType(SelectableText)).textSpan!;
    expect(body.toPlainText(), 'See $shopLink.');
    TextSpan? linkSpan;
    body.visitChildren((span) {
      if (span is TextSpan && span.recognizer != null) linkSpan = span;
      return true;
    });
    // The full stop ends the sentence, not the address.
    expect(linkSpan!.text, shopLink);

    (linkSpan!.recognizer! as TapGestureRecognizer).onTap!();
    await tester.pumpAndSettle();
    expect(find.text('shop.example.com'), findsOneWidget);
  });

  testWidgets('Android is asked to open the link', (tester) async {
    final calls = <MethodCall>[];
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(platformChannel, (call) async {
      calls.add(call);
      return true;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(platformChannel, null));
    expect(await realOpen(Uri.parse(shopLink)), isTrue);
    expect(calls.single.method, 'openLink');
    expect(calls.single.arguments, {'address': shopLink});
  });
}
