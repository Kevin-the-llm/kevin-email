// Trash, reporting spam, and doing one thing to several threads.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';

import 'helpers.dart';

Future<void> chooseFromMenu(WidgetTester tester, String name) async {
  await tester.tap(find.byTooltip('Open menu'));
  await tester.pumpAndSettle();
  await tester.tap(find.descendant(of: find.byType(Drawer), matching: find.text(name)));
  await tester.pumpAndSettle();
}

Future<void> tapButton(WidgetTester tester, String tooltip) async {
  await tester.tap(find.byTooltip(tooltip));
  await tester.pumpAndSettle();
}

Future<List<String>> idsIn(FakeMailApi api, MailView view) async {
  final page = await api.threads(view);
  return [for (final thread in page.threads) thread.id];
}

/// A home from before the Trash view.
class OlderHome extends FakeMailApi {
  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async {
    if (view == MailView.trash) throw const NotBuiltYet();
    return super.threads(view, account: account, cursor: cursor);
  }
}

/// Refuses to change one thread.
class StubbornHome extends FakeMailApi {
  @override
  Future<ThreadSummary> act(String threadId, String action, {String? label, DateTime? until}) async {
    if (threadId == 't_water') throw const MailRefused('The mail server refused that.');
    return super.act(threadId, action, label: label, until: until);
  }
}

void main() {
  testWidgets('a deleted email is in Trash and comes back from there', (tester) async {
    final api = await pumpApp(tester);
    await api.act('t_water', 'trash');
    await chooseFromMenu(tester, 'Trash');
    await tester.tap(find.text('City Water'));
    await tester.pumpAndSettle();
    expect(find.textContaining('This is in Trash'), findsOneWidget);
    expect(find.text('Reply'), findsNothing);
    expect(find.byTooltip('Delete'), findsNothing);

    await tapButton(tester, 'Move to Inbox');
    expect(find.text('Nothing in Trash.'), findsOneWidget);
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
  });

  testWidgets('an older home server says that it needs an update', (tester) async {
    await pumpApp(tester, api: OlderHome());
    await chooseFromMenu(tester, 'Trash');
    expect(find.textContaining('needs an update'), findsOneWidget);
  });

  testWidgets('several threads are archived and come back together', (tester) async {
    final api = await pumpApp(tester);
    await tester.longPress(find.text('City Water'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Maple Street Dental')); // chooses it now, and does not open it
    await tester.pumpAndSettle();
    expect(find.bySemanticsLabel('2 selected'), findsOneWidget);

    await tapButton(tester, 'Archive');
    expect(find.text('2 archived'), findsOneWidget);
    expect(await idsIn(api, MailView.archived), containsAll(['t_water', 't_dental']));

    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(await idsIn(api, MailView.inbox), containsAll(['t_water', 't_dental']));
    expect(find.text('City Water'), findsOneWidget);
  });

  testWidgets('deleting archived mail can be undone to where it was', (tester) async {
    final api = await pumpApp(tester);
    await api.act('t_water', 'archive');
    await tester.ensureVisible(find.widgetWithText(TextButton, 'Archived'));
    await tester.tap(find.widgetWithText(TextButton, 'Archived'));
    await tester.pumpAndSettle();
    await tester.longPress(find.text('City Water'));
    await tester.pumpAndSettle();
    await tapButton(tester, 'Delete');
    expect(await idsIn(api, MailView.trash), ['t_water']);
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(await idsIn(api, MailView.archived), contains('t_water'));
    expect(await idsIn(api, MailView.inbox), isNot(contains('t_water')));
  });

  testWidgets('a refusal half way says how far it came', (tester) async {
    await pumpApp(tester, api: StubbornHome());
    await tester.longPress(find.text('Maple Street Dental'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('City Water'));
    await tester.pumpAndSettle();
    await tapButton(tester, 'Delete');
    expect(find.text('1 deleted. The rest did not work.'), findsOneWidget);
    expect(find.text('City Water'), findsOneWidget);
    expect(find.text('Maple Street Dental'), findsNothing);
  });

  testWidgets('back leaves the selection first', (tester) async {
    await pumpApp(tester);
    await tester.longPress(find.text('City Water'));
    await tester.pumpAndSettle();
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(find.byTooltip('Clear selection'), findsNothing);
    expect(find.text('City Water'), findsOneWidget);
  });

  testWidgets('discarding a draft leaves the conversation alone', (tester) async {
    final api = await pumpApp(tester);
    final draft = await api.saveDraft(
      const Outgoing(accountId: 'a_gmail', to: [], subject: 'Half written', bodyText: 'So far'),
    );
    await chooseFromMenu(tester, 'Drafts');
    await tester.longPress(find.text('Half written'));
    await tester.pumpAndSettle();
    await tapButton(tester, 'Discard draft');
    expect(api.drafts.containsKey(draft.id), isFalse);
    expect(find.text('Draft discarded'), findsOneWidget);
  });

  testWidgets('reporting an open email as spam, and taking that back', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.text('City Water'));
    await tester.pumpAndSettle();
    await tapButton(tester, 'More');
    await tester.tap(find.text('Report spam'));
    await tester.pumpAndSettle();
    expect(find.text('Reported as spam'), findsOneWidget);
    expect(await idsIn(api, MailView.kevinSpam), contains('t_water'));
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(await idsIn(api, MailView.inbox), contains('t_water'));
  });

  testWidgets('a picture chooses a thread on a wide screen', (tester) async {
    final api = await pumpApp(tester, size: desktop);
    await tester.tap(find.byTooltip('Select').first);
    await tester.pumpAndSettle();
    await tapButton(tester, 'Select all');
    await tapButton(tester, 'Mark read');
    expect(await idsIn(api, MailView.unread), isNot(contains('t_water')));
  });
}
