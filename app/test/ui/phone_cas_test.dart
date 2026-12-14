import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/server_cas.dart';
import 'package:kevinmail/ui/look.dart';
import 'package:kevinmail/ui/sign_in.dart';

import 'helpers.dart';

const _switchTitle = 'Trust certificates installed on this phone';

Future<void> _pump(WidgetTester tester, SignInScreen screen) async {
  tester.view.physicalSize = phone;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(theme: mailTheme(), home: screen));
  await tester.pumpAndSettle();
}

Future<void> _signIn(WidgetTester tester) async {
  await tester.enterText(find.widgetWithText(TextField, "Kevin's address"), 'kevin.home');
  await tester.enterText(find.widgetWithText(TextField, 'Kevin login'), 'alex');
  await tester.enterText(find.widgetWithText(TextField, 'Password'), 'pw');
  await tester.tap(find.text('Sign in'));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('no switch without onPhoneCas (the web app)', (tester) async {
    await _pump(tester, SignInScreen(onSignIn: (a, u, p) async {}));
    expect(find.text(_switchTitle), findsNothing);
  });

  testWidgets('turning the switch on shows which CAs are trusted', (tester) async {
    final asked = <bool>[];
    await _pump(
      tester,
      SignInScreen(
        onSignIn: (a, u, p) async {},
        askAddress: true,
        onPhoneCas: (on) async {
          asked.add(on);
          return ServerCas(phoneCas: on, pems: const ['pem'], names: const ['CN=homeserver-internal-ca']);
        },
      ),
    );
    expect(find.text(_switchTitle), findsOneWidget);
    await tester.ensureVisible(find.text(_switchTitle));
    await tester.tap(find.text(_switchTitle));
    await tester.pumpAndSettle();
    expect(asked, [true]);
    expect(screenText(tester), contains('trusts only: CN=homeserver-internal-ca'));
  });

  testWidgets('on with nothing installed says so', (tester) async {
    await _pump(
      tester,
      SignInScreen(
        onSignIn: (a, u, p) async {},
        askAddress: true,
        cas: const ServerCas(phoneCas: true),
        onPhoneCas: (on) async => ServerCas(phoneCas: on),
      ),
    );
    expect(screenText(tester), contains('No CA certificate is installed on this phone'));
  });

  testWidgets('a bundled CA hides the switch', (tester) async {
    await _pump(
      tester,
      SignInScreen(
        onSignIn: (a, u, p) async {},
        askAddress: true,
        cas: const ServerCas(bundled: true),
        onPhoneCas: (on) async => const ServerCas(bundled: true),
      ),
    );
    expect(find.text(_switchTitle), findsNothing);
    expect(screenText(tester), contains("trusts your home server's own certificate"));
  });

  testWidgets('an untrusted certificate says what to do, not "can\'t be reached"', (tester) async {
    await _pump(
      tester,
      SignInScreen(
        onSignIn: (a, u, p) async => throw const UntrustedServer(),
        askAddress: true,
        onPhoneCas: (on) async => ServerCas(phoneCas: on),
      ),
    );
    await _signIn(tester);
    expect(screenText(tester), contains("certificate this app doesn't trust"));
    expect(screenText(tester), isNot(contains("can't be reached")));
  });

  testWidgets('a refused phone CA keeps the switch off and says why', (tester) async {
    await _pump(
      tester,
      SignInScreen(
        onSignIn: (a, u, p) async {},
        askAddress: true,
        onPhoneCas: (on) async => throw const PhoneCasRefused(),
      ),
    );
    await tester.ensureVisible(find.text(_switchTitle));
    await tester.tap(find.text(_switchTitle));
    await tester.pumpAndSettle();
    expect(tester.widget<SwitchListTile>(find.byType(SwitchListTile)).value, isFalse);
    expect(screenText(tester), contains("can't be used, so this stays off"));
  });
}
