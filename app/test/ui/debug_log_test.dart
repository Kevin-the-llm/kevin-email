import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/platform/app_log.dart';
import 'package:kevinmail/ui/debug_log.dart';
import 'package:kevinmail/ui/look.dart';
import 'package:kevinmail/ui/settings.dart';

import 'helpers.dart';

/// Pumps [build] inside an app with a navigator, on a phone screen.
Future<void> pumpWithNavigator(WidgetTester tester, Widget Function(BuildContext) build) async {
  tester.view.physicalSize = phone;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(theme: mailTheme(), home: Builder(builder: build)));
  await tester.pumpAndSettle();
}

void main() {
  setUp(() {
    reportFacts = () async => (appVersion: '0.7.0', platform: 'android 35 Pixel 8');
  });

  AppLog aLog() => AppLog.forTest()
    ..add('app.started')
    ..add('watch.lost', {'error': 'SocketException'});

  testWidgets('the person sees the log, sends it, and reads Kevin\'s answer', (tester) async {
    final api = FakeMailApi();
    final log = aLog();
    await pumpWithNavigator(tester, (_) => DebugLogScreen(api: api, log: log));

    await tester.tap(find.text('Show what will be sent (2 lines)'));
    await tester.pumpAndSettle();
    expect(find.textContaining('watch.lost error=SocketException'), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'It froze on the inbox');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.debugReports.single, log.lines);
    expect(find.text('Kevin says'), findsOneWidget);
    expect(find.text('The log has 2 lines and no clear error.'), findsOneWidget);
  });

  testWidgets('a busy Kevin still keeps the report', (tester) async {
    final api = FakeMailApi()..kevinBusy = true;
    await pumpWithNavigator(tester, (_) => DebugLogScreen(api: api, log: aLog()));
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(find.text('Sent'), findsOneWidget);
    expect(find.text('Kevin is busy. Try again in a minute.'), findsOneWidget);
    expect(api.debugReports, hasLength(1));
  });

  testWidgets('after a crash the app asks once, and opens the log on yes', (tester) async {
    final api = FakeMailApi();
    final log = aLog()..crashPending = true;
    await pumpWithNavigator(
      tester,
      (context) => TextButton(onPressed: () => offerCrashReport(context, api, log: log), child: const Text('go')),
    );
    await tester.tap(find.text('go'));
    await tester.pumpAndSettle();
    expect(find.text('Something went wrong in Kevin Email'), findsOneWidget);
    await tester.tap(find.text('Look it over'));
    await tester.pumpAndSettle();
    expect(find.text('Send debug logs'), findsOneWidget);
    expect(log.crashPending, isFalse);
  });

  testWidgets('"Not now" stops the question until the next crash', (tester) async {
    final api = FakeMailApi();
    final log = aLog()..crashPending = true;
    await pumpWithNavigator(
      tester,
      (context) => TextButton(onPressed: () => offerCrashReport(context, api, log: log), child: const Text('go')),
    );
    await tester.tap(find.text('go'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Not now'));
    await tester.pumpAndSettle();
    expect(log.crashPending, isFalse);
    await tester.tap(find.text('go'));
    await tester.pumpAndSettle();
    expect(find.text('Something went wrong in Kevin Email'), findsNothing);
  });

  testWidgets('settings opens Send debug logs', (tester) async {
    await pumpWithNavigator(tester, (_) => SettingsScreen(api: FakeMailApi()));
    await tester.scrollUntilVisible(find.text('Send debug logs'), 100, scrollable: listScroller());
    await tester.ensureVisible(find.text('Send debug logs'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Send debug logs'));
    await tester.pumpAndSettle();
    expect(find.textContaining('It never holds your mail'), findsOneWidget);
  });
}
