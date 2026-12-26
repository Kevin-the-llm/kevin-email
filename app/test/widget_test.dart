import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/secret_store.dart';
import 'package:kevinmail/main.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/platform/home.dart';
import 'package:kevinmail/platform/notifier.dart';

import 'data/fake_home_http.dart';

class _QuietNotifier implements MailNotifier {
  @override
  Future<bool> ask() async => false;
  @override
  Future<void> cancel(String threadId) async {}
  @override
  Future<void> cancelAll() async {}
  @override
  Future<void> show({
    required String threadId,
    required String title,
    required String text,
    Uint8List? logo,
    String? letter,
    List<String> actions = allActions,
    bool quiet = false,
  }) async {}
}

/// An answer from one of the API's example files.
HomeResponse example(String name) => HomeResponse(200, File('../shared/api/examples/$name.json').readAsStringSync());

/// A home server that knows the login and the calls the inbox makes.
FakeHomeHttp homeServer() {
  final http = FakeHomeHttp();
  http.on('/api/auth/login', (_) => FakeHomeHttp.json(200, loginOk, cookies: {'refreshToken': 'r1'}));
  http.on('/.well-known/kevin', (_) => FakeHomeHttp.json(200, {'version': 1, 'mail': 'https://post.home.example'}));
  final onlyPage = jsonDecode(File('../shared/api/examples/ThreadPage.json').readAsStringSync()) as Map<String, dynamic>;
  onlyPage['next_cursor'] = null;
  http.on('/v1/threads', (_) => FakeHomeHttp.json(200, onlyPage));
  http.on('/v1/settings', (_) => example('Settings'));
  http.on('/v1/me', (_) => example('Me'));
  http.on('/v1/briefing', (_) => example('Briefing'));
  http.on('/v1/connection', (_) => example('Connection'));
  return http;
}

Home homeOver(FakeHomeHttp http) => Home.over(
  http: http,
  store: MemorySecretStore(),
  box: MemorySealedBox(),
  notifier: _QuietNotifier(),
  kevinBase: 'https://kevin.example.com',
  mailBase: 'https://mail.example.com',
);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
      .setMockMethodCallHandler(platformChannel, (call) async => null));

  testWidgets('starts on sign-in, asking where Kevin is', (tester) async {
    await tester.pumpWidget(KevinMailApp(home: homeOver(homeServer())));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(TextField, "Kevin's address"), findsOneWidget);
  });

  testWidgets('the demo opens sample mail without asking home', (tester) async {
    final http = homeServer();
    await tester.pumpWidget(KevinMailApp(home: homeOver(http)));
    await tester.pumpAndSettle();
    await tester.tap(find.text('No server yet? Try the demo'));
    await tester.pumpAndSettle();
    expect(find.text('Sign in'), findsNothing);
    expect(find.textContaining('Cabin'), findsWidgets);
    expect(http.sent, isEmpty, reason: 'the demo never calls a server');
  });

  testWidgets('Sign out in Settings asks first, then goes back to sign-in', (tester) async {
    final http = homeServer();
    http.on('/api/auth/logout', (_) => FakeHomeHttp.json(200, {}));
    final live = StreamController<List<int>>();
    http.streamAnswers.add((_) => HomeStream(200, live.stream, () async => live.close()));
    final home = homeOver(http);
    await home.signIn(address: 'kevin.home.example', email: 'alex@example.com', password: 'pw');
    await tester.pumpWidget(KevinMailApp(home: home));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Account and settings'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Sign out'), 200, scrollable: find.byType(Scrollable).last);
    await tester.ensureVisible(find.text('Sign out'));
    await tester.pumpAndSettle();

    await tester.tap(find.text('Sign out'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Stay signed in'));
    await tester.pumpAndSettle();
    expect(home.signedIn.value, isTrue);

    await tester.tap(find.text('Sign out'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Sign out'));
    await tester.pumpAndSettle();
    // Hanging up the live connection needs real time, not the test's clock.
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
    await tester.pumpAndSettle();
    expect(home.signedIn.value, isFalse);
    expect(find.widgetWithText(TextField, 'Kevin login'), findsOneWidget);
    expect(http.sent.last.url.path, '/api/auth/logout');
  });

  testWidgets('signing in opens the real inbox from the mail host', (tester) async {
    final http = homeServer();
    final live = StreamController<List<int>>();
    http.streamAnswers.add((_) => HomeStream(200, live.stream, () async => live.close()));
    final home = homeOver(http);
    await tester.pumpWidget(KevinMailApp(home: home));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, "Kevin's address"), 'kevin.home.example');
    await tester.enterText(find.widgetWithText(TextField, 'Kevin login'), 'alex@example.com');
    await tester.enterText(find.widgetWithText(TextField, 'Password'), 'pw');
    await tester.tap(find.text('Sign in'));
    await tester.pumpAndSettle();
    expect(find.text('Sign in'), findsNothing);
    final hosts = <String>{};
    for (final request in http.sent) {
      hosts.add(request.url.host);
    }
    expect(hosts, containsAll(['kevin.home.example', 'post.home.example']));
    expect(hosts, isNot(contains('mail.home.example')), reason: 'no host name is guessed');

    // Hang up the live connection, so no retry timer outlives the test.
    unawaited(home.watch!.stop());
    await tester.pump(const Duration(minutes: 2));
  });

  testWidgets('a menu opened right after signing in stays open', (tester) async {
    // Android is slow to start the background service, so sign-in is still
    // finishing while the inbox already shows.
    final serviceStarted = Completer<void>();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(platformChannel, (
      call,
    ) async {
      if (call.method == 'backgroundOn') await serviceStarted.future;
      return null;
    });
    final http = homeServer();
    final live = StreamController<List<int>>();
    http.streamAnswers.add((_) => HomeStream(200, live.stream, () async => live.close()));
    final home = homeOver(http);
    await tester.pumpWidget(KevinMailApp(home: home));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, "Kevin's address"), 'kevin.home.example');
    await tester.enterText(find.widgetWithText(TextField, 'Kevin login'), 'alex@example.com');
    await tester.enterText(find.widgetWithText(TextField, 'Password'), 'pw');
    await tester.tap(find.text('Sign in'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Open menu'));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(ListTile, 'Settings'), findsOneWidget);

    serviceStarted.complete();
    await tester.pumpAndSettle();
    expect(find.widgetWithText(ListTile, 'Settings'), findsOneWidget);

    unawaited(home.watch!.stop());
    await tester.pump(const Duration(minutes: 2));
  });
}
