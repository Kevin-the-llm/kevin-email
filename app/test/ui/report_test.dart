import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/ui/report.dart';

import 'thread_test.dart' show openCabin;

void main() {
  late List<Uri> opened;

  setUp(() {
    opened = [];
    openReport = (address) async {
      opened.add(address);
      return null;
    };
  });

  test('a report goes to this app and quotes only Kevin\'s words', () {
    final address = reportAddress('Summary', 'First point\nSecond point');
    expect(address.toString(), startsWith('$reportIssuesAddress?'));
    expect(address.queryParameters['title'], "Report: Kevin's summary");
    final body = address.queryParameters['body']!;
    expect(body, contains('**What Kevin wrote (Summary)**'));
    expect(body, contains('> First point\n> Second point'));
  });

  test('long words are cut so the address stays short', () {
    final address = reportAddress('Answer', 'a' * 20000);
    expect(address.toString().length, lessThan(8000));
    expect(address.queryParameters['body'], contains('…'));
  });

  test('long words in Russian, Chinese or emoji fit too', () {
    for (final letter in ['Я', '汉', '😀']) {
      final address = reportAddress('Answer', letter * 3000);
      expect(address.toString().length, lessThan(8000), reason: letter);
      expect(address.queryParameters['body'], contains('$letter…'));
    }
  });

  test('many short lines still fit, with their "> " counted', () {
    final address = reportAddress('Answer', 'a\n' * 5000);
    expect(address.toString().length, lessThan(8000));
  });

  testWidgets('the summary flag asks first, then opens the report', (tester) async {
    await openCabin(tester);
    final summaryFlag = find.byTooltip('Report this answer').first;
    await tester.ensureVisible(summaryFlag);
    await tester.pumpAndSettle();
    await tester.tap(summaryFlag);
    await tester.pumpAndSettle();
    expect(find.text('Report what Kevin wrote?'), findsOneWidget);

    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(opened, isEmpty);

    await tester.tap(summaryFlag);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Open GitHub'));
    await tester.pumpAndSettle();
    expect(opened, hasLength(1));
    expect(opened.single.queryParameters['title'], "Report: Kevin's summary");
  });

  testWidgets('a failed open tells the person', (tester) async {
    openReport = (address) async => 'No browser could open the report.';
    await openCabin(tester);
    final summaryFlag = find.byTooltip('Report this answer').first;
    await tester.ensureVisible(summaryFlag);
    await tester.pumpAndSettle();
    await tester.tap(summaryFlag);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Open GitHub'));
    await tester.pumpAndSettle();
    expect(find.text('No browser could open the report.'), findsOneWidget);
    expect(find.byType(SnackBar), findsOneWidget);
  });
}
