// Sharing one login with the other Kevin apps on the phone.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevin_shared_login/kevin_shared_login.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/secret_store.dart';
import 'package:kevinmail/main.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/platform/home.dart';
import 'package:kevinmail/platform/notifier.dart';
import 'package:kevinmail/ui/inbox.dart';

import 'data/fake_home_http.dart';
import 'data/other_apps.dart';

HomeResponse _example(String name) =>
    HomeResponse(200, File('../shared/api/examples/$name.json').readAsStringSync());

FakeHomeHttp _homeServer() {
  final onlyPage = jsonDecode(File('../shared/api/examples/ThreadPage.json').readAsStringSync()) as Map;
  onlyPage['next_cursor'] = null;
  final live = StreamController<List<int>>();
  final http = FakeHomeHttp()
    ..on('/.well-known/kevin', (_) => FakeHomeHttp.json(200, {'mail': 'https://mail.example.com'}))
    ..on('/v1/me', (_) => _example('Me'))
    ..on('/v1/threads', (_) => FakeHomeHttp.json(200, onlyPage))
    ..on('/v1/settings', (_) => _example('Settings'))
    ..on('/v1/briefing', (_) => _example('Briefing'))
    ..on('/api/auth/login', (_) => FakeHomeHttp.json(200, {'token': 'own-token'}, cookies: {'refreshToken': 'r1'}))
    ..on('/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 'new-token'}, cookies: {'refreshToken': 'r2'}))
    ..on('/api/auth/logout', (_) => FakeHomeHttp.json(200, {}));
  http.streamAnswers.add((_) => HomeStream(200, live.stream, () async => live.close()));
  return http;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late FakeHomeHttp http;
  late MemorySealedBox box;
  late FakeOtherApps otherApps;
  late Home home;

  setUp(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(platformChannel, (call) async => null);
    http = _homeServer();
    box = MemorySealedBox();
    otherApps = FakeOtherApps();
    home = Home.over(
      http: http,
      store: MemorySecretStore(),
      box: box,
      notifier: const NoNotifier(),
      kevinBase: 'https://kevin.example.com',
      mailBase: 'https://mail.example.com',
      sharedLogin: otherApps,
    );
  });

  Future<void> signIn() => home.signIn(address: 'kevin.example.com', email: 'a@b.c', password: 'pw');

  group('borrowing', () {
    setUp(() => otherApps.answer = BorrowAnswer.lent(lentLogin()));

    test('uses the login of another app and watches for mail', () async {
      await box.put('old', Uint8List(1));

      expect(await home.borrowLogin(), BorrowResult.borrowed);

      expect(home.signedIn.value, isTrue);
      expect(home.watch!.running, isTrue);
      expect(http.sent.last.headers['Authorization'], 'Bearer lent-token');
      expect(box.files, isNot(contains('old')), reason: "the copy can be somebody else's");
    });

    test('says so when the mail service does not let the person in', () async {
      http.answers['/v1/me'] = [(_) => FakeHomeHttp.json(401, {})];

      expect(await home.borrowLogin(), BorrowResult.notAllowed);
      expect(home.signedIn.value, isFalse);
      expect(otherApps.areSignedOut, isFalse);
    });

    test('says so away from home', () async {
      http.down = true;
      expect(await home.borrowLogin(), BorrowResult.notHome);
    });

    test('a borrowed login is not lent on', () async {
      await home.borrowLogin();
      expect((await home.lendLogin(null)).status, BorrowStatus.signedOut);
    });
  });

  group('lending', () {
    test('lends nothing when signed out', () async {
      expect((await home.lendLogin(null)).status, BorrowStatus.signedOut);
    });

    test('lends the own login, and renews a refused one', () async {
      await signIn();

      final lent = (await home.lendLogin(null)).login!;
      final renewed = (await home.lendLogin('own-token')).login!;

      expect(lent.accessToken, 'own-token');
      expect(lent.kevinAddress, 'https://kevin.example.com');
      expect(lent.pictureKey, 'r1');
      expect(renewed.accessToken, 'new-token');
      expect(renewed.pictureKey, 'r2');
      expect(renewed.loginId, lent.loginId);
    });
  });

  group('the app', () {
    /// As on a phone, where the app is on the screen a moment after it started.
    Future<void> openApp(WidgetTester tester) async {
      await tester.pumpWidget(KevinMailApp(home: home));
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pumpAndSettle();
    }

    testWidgets('opens signed in, and signs out when another app says so', (tester) async {
      otherApps.answer = BorrowAnswer.lent(lentLogin());
      await openApp(tester);
      expect(find.byType(InboxList), findsOneWidget);

      await tester.runAsync(() => otherApps.lender.signOut());
      await tester.pumpAndSettle();

      expect(find.text('Sign in'), findsOneWidget);
      expect(otherApps.refusedTokens, hasLength(1), reason: 'it must not borrow again');
    });

    testWidgets('says why the login of another app can not be used', (tester) async {
      otherApps.answer = const BorrowAnswer.notHome();
      await openApp(tester);
      expect(find.textContaining('signed in to another Kevin app'), findsOneWidget);
    });

    testWidgets('Sign out warns about the other apps and signs them out', (tester) async {
      otherApps.waitingChanges = 2;
      await signIn();
      await openApp(tester);
      await tester.tap(find.byTooltip('Account and settings'));
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(find.text('Sign out'), 200, scrollable: find.byType(Scrollable).last);
      await tester.ensureVisible(find.text('Sign out'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Sign out'));
      await tester.pumpAndSettle();
      expect(find.textContaining('2 changes in them not sent home yet will be lost'), findsOneWidget);

      await tester.tap(find.text('Sign out').last);
      await tester.pumpAndSettle();
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
      await tester.pumpAndSettle();

      expect(home.signedIn.value, isFalse);
      expect(otherApps.areSignedOut, isTrue);
    });
  });
}
