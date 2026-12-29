// Adding a Gmail account with Google's sign-in, over stand-ins for Google and home.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/http_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/platform/google_sign_in.dart';
import 'package:kevinmail/ui/look.dart';
import 'package:kevinmail/ui/settings.dart';
import 'package:kevinmail/ui/sign_in.dart';

const _button = 'Log into Google';

class _Google implements GoogleSignIn {
  String? code = 'one-time';
  bool fails = false;
  final askedFor = <String>[];

  @override
  bool isOffered = true;

  @override
  Future<String?> askForCode(String clientId) async {
    askedFor.add(clientId);
    if (fails) throw const GoogleSignInFailed();
    return code;
  }
}

class _BrokenServer extends FakeMailApi {
  @override
  Future<String?> googleClientId() async => throw const MailError(500);
}

void main() {
  late _Google google;
  late FakeMailApi api;

  setUp(() {
    google = _Google();
    googleSignIn = google;
    api = FakeMailApi()..googleClient = 'home-client';
  });
  tearDown(() => googleSignIn = const AndroidGoogleSignIn());

  Future<void> openScreen(WidgetTester tester, MailApi mailApi) async {
    final openButton = Builder(
      builder: (context) => TextButton(
        onPressed: () =>
            Navigator.of(context)
                .push(MaterialPageRoute<void>(builder: (_) => AddAccountScreen(api: mailApi))),
        child: const Text('Open'),
      ),
    );
    await tester.pumpWidget(
      MaterialApp(key: UniqueKey(), theme: mailTheme(Brightness.light), home: openButton),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
  }

  Future<void> signIn(WidgetTester tester) async {
    await tester.tap(find.text(_button));
    await tester.pumpAndSettle();
  }

  testWidgets('one tap adds the account and closes the screen', (tester) async {
    await openScreen(tester, api);
    await signIn(tester);
    expect(google.askedFor, ['home-client']);
    expect(api.googleCodes, ['one-time']);
    expect(find.byType(AddAccountScreen), findsNothing);
  });

  testWidgets('saying no at Google changes nothing', (tester) async {
    google.code = null;
    await openScreen(tester, api);
    await signIn(tester);
    expect(api.googleCodes, isEmpty);
    expect(find.text(_button), findsOneWidget);
    expect(find.byType(AddAccountScreen), findsOneWidget);
  });

  testWidgets('a failure on the phone or at home is shown, and can be tried again', (tester) async {
    google.fails = true;
    await openScreen(tester, api);
    await signIn(tester);
    expect(find.textContaining("Logging into Google didn't work on this phone"), findsOneWidget);

    google.fails = false;
    google.code = '';
    await signIn(tester);
    expect(find.text('Google did not accept that login. Try again.'), findsOneWidget);

    google.code = 'one-time';
    await signIn(tester);
    expect(find.byType(AddAccountScreen), findsNothing);
  });

  testWidgets('no button without a client at home, on other builds, or for other mail', (
    tester,
  ) async {
    await openScreen(tester, FakeMailApi());
    expect(find.text(_button), findsNothing);

    await openScreen(tester, _BrokenServer());
    expect(find.text(_button), findsNothing);

    await openScreen(tester, api);
    expect(find.text(_button), findsOneWidget);
    await tester.tap(find.text('Other IMAP'));
    await tester.pumpAndSettle();
    expect(find.text(_button), findsNothing);

    google.isOffered = false;
    await openScreen(tester, api);
    expect(find.text(_button), findsNothing);
  });

  group('contacts in the settings', () {
    Future<void> openSettings(WidgetTester tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        MaterialApp(
          key: UniqueKey(),
          theme: mailTheme(Brightness.light),
          home: SettingsScreen(api: api),
        ),
      );
      await tester.pumpAndSettle();
    }

    testWidgets('the button logs in, and then says that contacts are connected', (tester) async {
      await openSettings(tester);
      api.googleContactsShared = true;
      await signIn(tester);
      expect(api.googleCodes, ['one-time']);
      expect(find.text(_button), findsNothing);
      expect(find.text('Google contacts'), findsOneWidget);
    });

    testWidgets('a no or a failure leaves the button', (tester) async {
      await openSettings(tester);
      google.code = null;
      await signIn(tester);
      expect(api.googleCodes, isEmpty);
      expect(find.text(_button), findsOneWidget);

      google.fails = true;
      await signIn(tester);
      expect(find.textContaining("Logging into Google didn't work"), findsOneWidget);
      expect(find.text(_button), findsOneWidget);
    });

    testWidgets('no row on other builds, without a client, or with an older server', (
      tester,
    ) async {
      api.googleContactsShared = null;
      await openSettings(tester);
      expect(find.text('Google contacts'), findsNothing);

      api.googleContactsShared = false;
      api.googleClient = null;
      await openSettings(tester);
      expect(find.text('Google contacts'), findsNothing);

      api.googleClient = 'home-client';
      google.isOffered = false;
      await openSettings(tester);
      expect(find.text('Google contacts'), findsNothing);
    });
  });
}
