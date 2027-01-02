// Blocking a sender, the blocked senders in Settings, and Subscriptions.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';

import 'helpers.dart';

const _loaf = 'news@weeklyloaf.example.com';
const _trailhead = 'orders@trailhead.example.com';

/// A home server from before blocking and subscriptions.
class _OlderHome extends FakeMailApi {
  @override
  Future<List<BlockedSender>> blockedSenders() async => throw const NotBuiltYet();

  @override
  Future<SubscriptionList> subscriptions() async => throw const NotBuiltYet();
}

/// A sender that gives no safe way out.
class _NoWayOut extends FakeMailApi {
  @override
  Future<String?> unsubscribe(String accountId, String email) async => throw const MailRefused('No safe way.');
}

void main() {
  Future<void> tap(WidgetTester tester, Finder finder) async {
    await tester.tap(finder);
    await tester.pumpAndSettle();
  }

  Future<void> openSubscriptions(WidgetTester tester) async {
    await tap(tester, find.byTooltip('Open menu'));
    final entry = find.text('Subscriptions');
    await tester.scrollUntilVisible(entry, 100, scrollable: find.byType(Scrollable).last);
    await tap(tester, entry);
  }

  /// Taps the Unsubscribe button in the row of [name], and says yes.
  Future<void> unsubscribe(WidgetTester tester, String name) async {
    final row = find.ancestor(of: find.text(name), matching: find.byType(ListTile));
    await tap(tester, find.descendant(of: row, matching: find.text('Unsubscribe')));
    await tap(tester, find.widgetWithText(FilledButton, 'Unsubscribe'));
  }

  Future<void> openBlockedSenders(WidgetTester tester) async {
    await tap(tester, find.byTooltip('Account and settings'));
    await tester.scrollUntilVisible(find.text('Blocked senders'), 200, scrollable: listScroller());
    await tester.ensureVisible(find.text('Blocked senders'));
    await tester.pumpAndSettle();
    await tap(tester, find.text('Blocked senders'));
  }

  testWidgets('a sender is blocked from the mail, with an Undo', (tester) async {
    final api = await pumpApp(tester);
    await tap(tester, find.textContaining('Dana Whitfield'));
    await tap(tester, find.byTooltip('More'));
    await tap(tester, find.textContaining(RegExp(r'^Block ')));
    expect(api.blocked, hasLength(1));
    expect(find.textContaining('You blocked'), findsOneWidget);

    await tap(tester, find.text('Undo'));
    expect(api.blocked, isEmpty);
    expect(find.textContaining('You blocked'), findsNothing);
  });

  testWidgets('a blocked sender is let in again from the mail', (tester) async {
    final api = await pumpApp(tester);
    await tap(tester, find.textContaining('Dana Whitfield'));
    await tap(tester, find.byTooltip('More'));
    await tap(tester, find.textContaining(RegExp(r'^Block ')));
    await tap(tester, find.widgetWithText(TextButton, 'Unblock'));
    expect(api.blocked, isEmpty);
  });

  testWidgets('Settings lists the blocked senders', (tester) async {
    final api = FakeMailApi();
    api.blocked[_loaf] = DateTime.utc(2026, 12, 4, 17);
    await pumpApp(tester, api: api);
    await openBlockedSenders(tester);
    expect(find.text(_loaf), findsOneWidget);
    await tap(tester, find.text('Unblock'));
    expect(api.blocked, isEmpty);
    expect(screenText(tester), contains('You block nobody'));
  });

  testWidgets('Subscriptions are listed, and one is ended', (tester) async {
    final api = await pumpApp(tester);
    await openSubscriptions(tester);
    expect(screenText(tester), contains('12 emails. Latest: '));
    await unsubscribe(tester, 'The Weekly Loaf');
    expect(api.unsubscribed.keys, [_loaf]);
    expect(find.text('Unsubscribed from The Weekly Loaf'), findsOneWidget);
    expect(find.text('Unsubscribe'), findsOneWidget);
  });

  testWidgets('a sender with only a website can be blocked instead', (tester) async {
    final api = await pumpApp(tester);
    await openSubscriptions(tester);
    await unsubscribe(tester, 'Trailhead Outfitters');
    expect(find.text('trailhead.example.com'), findsOneWidget);
    await tap(tester, find.text('Block instead'));
    expect(api.unsubscribed, isEmpty);
    expect(api.blocked.keys, [_trailhead]);
    expect(screenText(tester), contains('Blocked. New mail goes to Kevin/Spam.'));
  });

  testWidgets('a sender without a safe way out can be blocked', (tester) async {
    final api = await pumpApp(tester, api: _NoWayOut());
    await openSubscriptions(tester);
    await unsubscribe(tester, 'The Weekly Loaf');
    expect(find.text('No safe way.'), findsOneWidget);
    await tap(tester, find.text('Block'));
    expect(api.blocked.keys, [_loaf]);
  });

  testWidgets("a tap on a subscription shows the sender's mail", (tester) async {
    await pumpApp(tester);
    await openSubscriptions(tester);
    await tap(tester, find.text('The Weekly Loaf'));
    expect(find.text('From The Weekly Loaf'), findsOneWidget);
    expect(find.text('Messages that match'), findsOneWidget);
  });

  testWidgets("the web layout shows a subscription's mail beside the list", (tester) async {
    await pumpApp(tester, size: desktop);
    await tap(tester, find.text('Subscriptions'));
    await tap(tester, find.text('Trailhead Outfitters').last);
    expect(find.text('From Trailhead Outfitters'), findsOneWidget);
    expect(find.text('Unsubscribe'), findsWidgets);
  });

  testWidgets('an older home server needs an update first', (tester) async {
    await pumpApp(tester, api: _OlderHome());
    await openSubscriptions(tester);
    expect(screenText(tester), contains('needs an update'));
  });
}
