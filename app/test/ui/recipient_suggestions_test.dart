// The list of contacts under To in Compose.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/platform/phone_contacts.dart';

import 'helpers.dart';

class _FakePhoneContacts implements PhoneContacts {
  int reads = 0;

  @override
  Future<List<Address>> read() async {
    reads++;
    return const [Address(name: 'Daniel Reyes', email: 'daniel@example.org')];
  }
}

/// A server from before suggestions.
class _NoContacts extends FakeMailApi {
  @override
  Future<List<Address>> contacts() async => throw Exception('not found');
}

void main() {
  late _FakePhoneContacts phone;

  setUp(() => phoneContacts = phone = _FakePhoneContacts());
  tearDown(() => phoneContacts = const AndroidPhoneContacts());

  final to = find.byWidgetPredicate((widget) => widget is TextField && widget.decoration?.hintText == 'Add someone');
  final suggestions = find.byType(ListTile);
  Finder chip(String name) => find.widgetWithText(InputChip, name);

  Future<void> openCompose(WidgetTester tester, {FakeMailApi? api, Size size = const Size(390, 844)}) async {
    await pumpApp(tester, api: api, size: size);
    await tester.tap(find.text('Compose'));
    await tester.pumpAndSettle();
  }

  Future<void> type(WidgetTester tester, String text) async {
    await tester.enterText(to, text);
    await tester.pumpAndSettle();
  }

  testWidgets('the list changes with each letter, and a tap adds the person', (tester) async {
    await openCompose(tester);
    expect(phone.reads, 0);
    await type(tester, 'd');
    // The phone was asked when the field got focus; its contacts come with the next letter.
    await type(tester, 'da');
    expect(find.text('dana@example.com'), findsOneWidget);
    expect(find.text('daniel@example.org'), findsOneWidget);
    await type(tester, 'dana');
    expect(suggestions, findsOneWidget);

    await tester.tap(find.text('dana@example.com'));
    await tester.pumpAndSettle();
    expect(chip('Dana Whitfield'), findsOneWidget);
    expect(suggestions, findsNothing);
    expect(tester.widget<TextField>(to).controller!.text, isEmpty);

    await type(tester, 'dana');
    expect(suggestions, findsNothing);
    expect(phone.reads, 1);
  });

  testWidgets('the arrow keys and Enter pick a suggestion on the web', (tester) async {
    await openCompose(tester, size: desktop);
    await type(tester, 'd');
    await type(tester, 'da');
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(chip('Daniel Reyes'), findsOneWidget);
    expect(chip('Dana Whitfield'), findsNothing);
  });

  testWidgets('Enter takes a full address as typed, not a longer one that starts the same', (tester) async {
    await openCompose(tester);
    await type(tester, 'dana@example.co');
    expect(suggestions, findsOneWidget);
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(chip('dana@example.co'), findsOneWidget);
    expect(chip('Dana Whitfield'), findsNothing);
  });

  testWidgets('a pick keeps the recipients typed before it', (tester) async {
    await openCompose(tester);
    await type(tester, 'pat@example.com, sam');
    await tester.tap(find.text('sam@example.com'));
    await tester.pumpAndSettle();
    expect(chip('pat@example.com'), findsOneWidget);
    expect(chip('Sam Okafor'), findsOneWidget);
  });

  testWidgets('without contacts from home the field still works', (tester) async {
    await openCompose(tester, api: _NoContacts());
    await type(tester, 'dana@example.com');
    expect(find.byType(SnackBar), findsNothing);
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(chip('dana@example.com'), findsOneWidget);
  });

  testWidgets("Android's contacts are read, and a refusal gives none", (tester) async {
    final messenger = tester.binding.defaultBinaryMessenger;
    addTearDown(() => messenger.setMockMethodCallHandler(platformChannel, null));
    messenger.setMockMethodCallHandler(platformChannel, (call) async {
      expect(call.method, 'phoneContacts');
      return [
        {'name': '', 'email': 'pat@example.com'},
      ];
    });
    final found = await const AndroidPhoneContacts().read();
    expect(found.single.shown, 'pat@example.com');

    messenger.setMockMethodCallHandler(platformChannel, (call) async => throw PlatformException(code: 'platform'));
    expect(await const AndroidPhoneContacts().read(), isEmpty);
  });
}
