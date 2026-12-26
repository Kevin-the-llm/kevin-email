import 'package:flutter_test/flutter_test.dart';
import 'package:kevin_shared_login/kevin_shared_login.dart';
import 'package:kevinmail/data/borrowed_login.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/secret_store.dart';

import 'other_apps.dart';

void main() {
  late FakeOtherApps otherApps;
  late BorrowedLogin login;

  setUp(() async {
    otherApps = FakeOtherApps();
    login = BorrowedLogin(sharedLogin: otherApps, store: MemorySecretStore());
    await login.keep(lentLogin());
  });

  test('a refused token goes back to the lender, who gives a new one', () async {
    otherApps.answer = BorrowAnswer.lent(lentLogin(token: 'new-token'));

    login.tokenRefused('lent-token');

    expect(await login.token(), 'new-token');
    expect(otherApps.refusedTokens, ['lent-token']);
  });

  test('away from home the login is kept', () async {
    otherApps.answer = const BorrowAnswer.notHome();

    await expectLater(login.renew(), throwsA(isA<NotHome>()));
    expect(await login.hasLogin(), isTrue);
  });

  test('it ends when the lender signed out', () async {
    otherApps.answer = const BorrowAnswer.signedOut();

    await expectLater(login.renew(), throwsA(isA<SignInAgain>()));
    expect(await login.hasLogin(), isFalse);
  });

  test('it ends when somebody signed in again at the lender', () async {
    otherApps.answer = BorrowAnswer.lent(lentLogin(loginId: 'login-2'));

    await expectLater(login.renew(), throwsA(isA<SignInAgain>()));
    expect(await login.hasLogin(), isFalse);
  });
}
