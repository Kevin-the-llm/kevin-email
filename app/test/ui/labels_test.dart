// Gmail labels: in the menu, on an open email, and on several at once.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/labels.dart';

import 'helpers.dart';

Future<List<String>> labelsOf(FakeMailApi api, String threadId) async => (await api.thread(threadId)).labels;

Future<void> tapText(WidgetTester tester, String words) async {
  await tester.tap(find.text(words));
  await tester.pumpAndSettle();
}

/// The check box of a label in the box that asks for them.
Finder boxOf(String name) => find.ancestor(of: find.text(name), matching: find.byType(CheckboxListTile));

/// Plain IMAP, which has no labels.
class HomeWithoutLabels extends FakeMailApi {
  @override
  Future<Map<String, List<String>>> labels() async => const {};
}

void main() {
  testWidgets('a label in the menu shows its mail', (tester) async {
    final api = FakeMailApi();
    await api.act('t_water', 'add_label', label: 'Receipts');
    await pumpApp(tester, api: api);
    await tester.tap(find.byTooltip('Open menu'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(
      find.descendant(of: find.byType(Drawer), matching: find.text('Receipts')),
      100,
      scrollable: find.descendant(of: find.byType(Drawer), matching: find.byType(Scrollable)).first,
    );
    final inMenu = find.descendant(of: find.byType(Drawer), matching: find.text('Receipts'));
    await tester.ensureVisible(inMenu);
    await tester.pumpAndSettle();
    await tester.tap(inMenu);
    await tester.pumpAndSettle();
    expect(find.text('City Water'), findsOneWidget);
    expect(find.text('Maple Street Dental'), findsNothing);
    // The row doesn't repeat the label that the list is for.
    expect(find.byType(LabelChips), findsNothing);

    await tapText(tester, 'Inbox');
    expect(find.text('Maple Street Dental'), findsOneWidget);
    expect(find.byType(LabelChips), findsOneWidget);
  });

  testWidgets('an open email gets a label and a new one', (tester) async {
    final api = await pumpApp(tester);
    await tapText(tester, 'City Water');
    await tester.tap(find.byTooltip('More'));
    await tester.pumpAndSettle();
    await tapText(tester, 'Labels');
    await tapText(tester, 'Trips');
    await tester.enterText(find.widgetWithText(TextField, 'New label'), 'House');
    await tapText(tester, 'Done');
    expect(await labelsOf(api, 't_water'), containsAll(['Trips', 'House']));
    expect(find.descendant(of: find.byType(LabelChips), matching: find.text('Trips')), findsOneWidget);
    expect(find.descendant(of: find.byType(LabelChips), matching: find.text('House')), findsOneWidget);

    await tapText(tester, 'Undo');
    expect(await labelsOf(api, 't_water'), isNot(anyOf(contains('Trips'), contains('House'))));
    expect(find.byType(LabelChips), findsNothing);
  });

  testWidgets('several emails: a label that some have goes on all, then off', (tester) async {
    final api = FakeMailApi();
    await api.act('t_water', 'add_label', label: 'Receipts');
    await pumpApp(tester, api: api);

    Future<void> openLabels() async {
      await tester.longPress(find.text('City Water'));
      await tester.pumpAndSettle();
      await tapText(tester, 'Maple Street Dental');
      await tester.tap(find.byTooltip('Labels'));
      await tester.pumpAndSettle();
    }

    await openLabels();
    expect(tester.widget<CheckboxListTile>(boxOf('Receipts').last).value, isNull);
    await tester.tap(boxOf('Receipts').last);
    await tester.pumpAndSettle();
    await tapText(tester, 'Done');
    expect(await labelsOf(api, 't_dental'), contains('Receipts'));
    await tapText(tester, 'Undo'); // the one that had it before keeps it
    expect(await labelsOf(api, 't_dental'), isNot(contains('Receipts')));
    expect(await labelsOf(api, 't_water'), contains('Receipts'));

    await openLabels();
    await tester.tap(boxOf('Receipts').last);
    await tester.pumpAndSettle();
    await tapText(tester, 'Done');
    await openLabels();
    await tester.tap(boxOf('Receipts').last);
    await tester.pumpAndSettle();
    await tapText(tester, 'Done');
    expect(await labelsOf(api, 't_dental'), isNot(contains('Receipts')));
    expect(await labelsOf(api, 't_water'), isNot(contains('Receipts')));
  });

  testWidgets('typing a known label in other letters makes no second one', (tester) async {
    final api = await pumpApp(tester);
    await tapText(tester, 'City Water');
    await tester.tap(find.byTooltip('More'));
    await tester.pumpAndSettle();
    await tapText(tester, 'Labels');
    await tester.enterText(find.widgetWithText(TextField, 'New label'), 'trips');
    await tapText(tester, 'Done');
    expect(await labelsOf(api, 't_water'), contains('Trips'));
    expect(api.labelNames, ['Receipts', 'Trips']);
  });

  testWidgets('an account without labels does not offer them', (tester) async {
    await pumpApp(tester, api: HomeWithoutLabels());
    await tester.longPress(find.text('City Water'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('Labels'), findsNothing);
    expect(find.byTooltip('Report spam'), findsOneWidget);
  });

  test('a label is known by its account and name', () {
    const label = MailLabel(accountId: 'a1', name: 'Trips');
    expect(label, const MailLabel(accountId: 'a1', name: 'Trips'));
    expect(label, isNot(const MailLabel(accountId: 'a2', name: 'Trips')));
  });
}
