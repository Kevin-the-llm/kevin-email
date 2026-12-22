// The box that asks for a label to search in.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/ui/search.dart';
import 'package:kevinmail/ui/widgets.dart';

import 'review_fixes_test.dart' show pushScreen;

void main() {
  testWidgets('choosing a label to search in closes its box without an error', (tester) async {
    await pushScreen(tester, SearchScreen(api: FakeMailApi()));
    for (final (typed, button) in [('Receipts', 'Use'), ('Trips', 'Any label')]) {
      await tester.ensureVisible(find.byType(SoftButton).last);
      await tester.pumpAndSettle();
      await tester.tap(find.byType(SoftButton).last);
      await tester.pumpAndSettle();
      await tester.enterText(find.widgetWithText(TextField, 'For example Receipts'), typed);
      await tester.tap(find.text(button));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byType(AlertDialog), findsNothing);
    }
    expect(find.text('Label'), findsOneWidget);
  });
}
