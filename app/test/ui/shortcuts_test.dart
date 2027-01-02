// Gmail's keyboard shortcuts in the wide layout.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/compose.dart';
import 'package:kevinmail/ui/search.dart';
import 'package:kevinmail/ui/thread.dart';

import 'helpers.dart';
import 'selecting_test.dart' show idsIn;

const _keys = {
  '#': LogicalKeyboardKey.digit3,
  '*': LogicalKeyboardKey.digit8,
  '?': LogicalKeyboardKey.slash,
  '/': LogicalKeyboardKey.slash,
  'Enter': LogicalKeyboardKey.enter,
};

/// Presses keys one after the other: "g i" is two.
Future<void> press(WidgetTester tester, String keys) async {
  for (final name in keys.split(' ')) {
    final key = _keys[name] ?? LogicalKeyboardKey(name.toLowerCase().codeUnitAt(0));
    await tester.sendKeyDownEvent(key, character: name);
    await tester.sendKeyUpEvent(key);
  }
  await tester.pumpAndSettle();
}

Future<FakeMailApi> pumpInbox(WidgetTester tester) async {
  final api = await pumpApp(tester, size: desktop);
  await press(tester, 'g i');
  return api;
}

String? openThread(WidgetTester tester) => tester.widgetList<ThreadView>(find.byType(ThreadView)).firstOrNull?.threadId;

void main() {
  testWidgets('go through the list, open, and close', (tester) async {
    final api = await pumpInbox(tester);
    final ids = await idsIn(api, MailView.inbox);
    await press(tester, 'j j k j');
    expect(openThread(tester), isNull);
    await press(tester, 'o');
    expect(openThread(tester), ids[1]);
    await press(tester, 'j');
    expect(openThread(tester), ids[2]);
    await press(tester, 'k');
    expect(openThread(tester), ids[1]);
    await press(tester, 'u');
    expect(openThread(tester), isNull);
    await press(tester, 'Enter');
    expect(openThread(tester), ids[1]);
  });

  testWidgets('archive in the list, undo, and go on with the next row', (tester) async {
    final api = await pumpInbox(tester);
    final ids = await idsIn(api, MailView.inbox);
    await press(tester, 'j e');
    expect(await idsIn(api, MailView.inbox), ids.sublist(1));
    await press(tester, 'z');
    expect(await idsIn(api, MailView.inbox), contains(ids.first));
    await press(tester, 'j #');
    expect(await idsIn(api, MailView.trash), hasLength(1));
  });

  testWidgets('the open email is archived and muted', (tester) async {
    final api = await pumpInbox(tester);
    await tester.tap(find.text('City Water'));
    await tester.pumpAndSettle();
    await press(tester, 'e');
    expect(await idsIn(api, MailView.archived), contains('t_water'));
    expect(openThread(tester), isNull);
    await press(tester, 'z');
    await press(tester, 'N');
    await tester.tap(find.text('City Water'));
    await tester.pumpAndSettle();
    await press(tester, 'm');
    expect((await api.thread('t_water')).muted, isTrue);
  });

  testWidgets('select several and change them together', (tester) async {
    final api = await pumpInbox(tester);
    await press(tester, '* a');
    await press(tester, 'I');
    for (final id in await idsIn(api, MailView.inbox)) {
      expect(await idsIn(api, MailView.unread), isNot(contains(id)));
    }
    await press(tester, 'j x');
    expect(find.byTooltip('Clear selection'), findsOneWidget);
    await press(tester, '* n');
    expect(find.byTooltip('Clear selection'), findsNothing);
  });

  testWidgets('reply goes on in the box, where letters are only letters', (tester) async {
    final api = await pumpInbox(tester);
    await tester.tap(find.text('City Water'));
    await tester.pumpAndSettle();
    await press(tester, 'r');
    await press(tester, 'e');
    await press(tester, '#');
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
    expect(openThread(tester), 't_water');
  });

  testWidgets('compose and send with Ctrl and Enter', (tester) async {
    final api = await pumpInbox(tester);
    await press(tester, 'c');
    expect(find.text('New message'), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, 'dana@example.com');
    await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.minLines == 8), 'See you there');
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pumpAndSettle();
    expect(find.byType(ComposeEditor), findsNothing);
    expect(api.sent.single.bodyText, startsWith('See you there'));
  });

  testWidgets('search, the other lists, and the help', (tester) async {
    await pumpInbox(tester);
    await press(tester, '?');
    expect(find.text('Keyboard shortcuts'), findsOneWidget);
    await press(tester, 'c');
    expect(find.text('New message'), findsNothing);
    await tester.tap(find.text('Close'));
    await tester.pumpAndSettle();
    await press(tester, 'g d');
    expect(find.text('Nothing in Drafts.'), findsOneWidget);
    await press(tester, '/');
    expect(find.byType(SearchView), findsOneWidget);
  });

  testWidgets('switched off in Settings', (tester) async {
    final api = await pumpInbox(tester);
    await tester.tap(find.text('Settings'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Keyboard shortcuts'), 200, scrollable: listScroller());
    await tester.pumpAndSettle();
    await tester.tap(find.text('Keyboard shortcuts'));
    await tester.pumpAndSettle();
    expect((await api.settings()).keyboardShortcuts, isFalse);
    await press(tester, 'c');
    expect(find.text('New message'), findsNothing);
  });

  test('swipes and shortcuts keep their names at home', () {
    final sent = const Settings(
      backgroundReading: true,
      spamLevel: 'normal',
      briefing: true,
      briefingTime: '08:00',
      theme: 'system',
      swipeLeft: Swipe.readUnread,
      keyboardShortcuts: false,
    ).toJson();
    expect((sent['swipe_left'], sent['keyboard_shortcuts']), ('read_unread', false));
    expect(sent.containsKey('swipe_right'), isFalse);
    expect(Settings.fromJson(sent).swipeLeft, Swipe.readUnread);
  });
}
