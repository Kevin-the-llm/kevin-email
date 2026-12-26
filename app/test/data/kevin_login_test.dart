import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/kevin_login.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/secret_store.dart';

import 'fake_home_http.dart';

void main() {
  late FakeHomeHttp http;
  late MemorySecretStore store;
  late KevinLogin login;

  setUp(() {
    http = FakeHomeHttp();
    store = MemorySecretStore();
    login = KevinLogin(http: http, authBase: 'https://kevin.example.com', store: store);
  });

  test('sign-in keeps the renewal key, never the password', () async {
    http.on('/api/auth/login', (_) => FakeHomeHttp.json(200, loginOk, cookies: {'refreshToken': 'r1'}));
    await login.signIn(' alex@example.com ', 'pw');
    expect(http.sent.single.json, {'email': 'alex@example.com', 'password': 'pw'});
    expect(store.values['kevin.refresh'], 'refreshToken=r1');
    expect(store.values.values.any((v) => v.contains('pw')), isFalse);
    expect(await login.token(), 't1');
  });

  test('two apps that ask at the same time get the same login id', () async {
    final ids = await Future.wait([login.loginId(), login.loginId()]);

    expect(ids.first, ids.last);
    expect(await login.loginId(), ids.first);
  });

  test('a token that another app was refused also ends an old token here', () async {
    var time = DateTime(2026);
    login = KevinLogin(
      http: http,
      authBase: 'https://kevin.example.com',
      store: store,
      now: () => time,
    );
    http.on('/api/auth/login', (_) => FakeHomeHttp.json(200, loginOk, cookies: {'refreshToken': 'r1'}));
    http.on('/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 'second-token'}));
    await login.signIn('a@b.c', 'pw');

    login.dropOldToken('older-token');
    expect(await login.token(), 't1');

    time = time.add(const Duration(minutes: 20));
    login.dropOldToken('older-token');
    expect(await login.token(), 'second-token');
  });

  test('sign-in errors are words to show', () async {
    for (final (status, body, words) in [
      (401, <String, dynamic>{}, 'Wrong email or password.'),
      (429, <String, dynamic>{}, 'Too many tries. Wait five minutes.'),
      (503, <String, dynamic>{}, 'Kevin is busy. Try again in a minute.'),
      (200, {'twoFAPending': true}, "This account asks for a second code. This app can't do that yet."),
    ]) {
      http.answers.clear();
      http.on('/api/auth/login', (_) => FakeHomeHttp.json(status, body));
      await expectLater(login.signIn('a@b.c', 'x'),
          throwsA(isA<SignInFailed>().having((e) => e.message, 'message', words)));
    }
  });

  test('calls at the same time share one renewal', () async {
    store.values
      ..['kevin.signed_in'] = '1'
      ..['kevin.refresh'] = 'refreshToken=r1';
    var renewals = 0;
    http.on('/api/auth/refresh', (req) {
      renewals++;
      expect(req.headers['Cookie'], 'refreshToken=r1');
      return FakeHomeHttp.json(200, {'token': 't2'}, cookies: {'refreshToken': 'r2'});
    });
    final tokens = await Future.wait([login.token(), login.token(), login.renew()]);
    expect(tokens, ['t2', 't2', 't2']);
    expect(renewals, 1);
    expect(store.values['kevin.refresh'], 'refreshToken=r2');
  });

  test('only a clear no ends the login', () async {
    store.values['kevin.signed_in'] = '1';
    http.on('/api/auth/refresh', (_) => FakeHomeHttp.json(502, {}));
    await expectLater(login.renew(), throwsA(isNot(isA<SignInAgain>())));
    expect(await login.hasLogin(), isTrue);

    http.answers.clear();
    http.on('/api/auth/refresh', (_) => FakeHomeHttp.json(401, {}));
    await expectLater(login.renew(), throwsA(isA<SignInAgain>()));
    expect(await login.hasLogin(), isFalse);
  });

  test('on the web the browser keeps the cookie', () async {
    http = FakeHomeHttp(platformCookies: true);
    login = KevinLogin(http: http, authBase: 'https://mail.example.com/kevin', store: store);
    http.on('/kevin/api/auth/login', (_) => FakeHomeHttp.json(200, loginOk, cookies: {'refreshToken': 'r1'}));
    http.on('/kevin/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 't2'}));
    await login.signIn('a@b.c', 'x');
    expect(store.values.containsKey('kevin.refresh'), isFalse);
    login.tokenRefused('t1');
    expect(await login.token(), 't2');
    expect(http.sent.last.headers.containsKey('Cookie'), isFalse);
  });

  test('on the web a reload tries the browser cookie', () async {
    http = FakeHomeHttp(platformCookies: true);
    login = KevinLogin(http: http, authBase: 'https://mail.example.com/kevin', store: MemorySecretStore());
    http.on('/kevin/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 't9'}));
    expect(await login.renew(), 't9');
    expect(await login.hasLogin(), isTrue);
  });

  test('on the web, sign-out needs the server to take the cookie away', () async {
    http = FakeHomeHttp(platformCookies: true);
    login = KevinLogin(http: http, authBase: 'https://mail.example.com/kevin', store: store);
    http.on('/kevin/api/auth/login', (_) => FakeHomeHttp.json(200, loginOk));
    http.on('/kevin/api/auth/logout', (_) => FakeHomeHttp.json(502, {}));
    http.on('/kevin/api/auth/logout', (_) => FakeHomeHttp.json(200, {}));
    await login.signIn('a@b.c', 'x');
    await expectLater(login.signOut(), throwsA(isA<NotHome>()));
    expect(await login.hasLogin(), isTrue);

    http.down = true;
    await expectLater(login.signOut(), throwsA(isA<NotHome>()));
    expect(await login.hasLogin(), isTrue);

    http.down = false;
    await login.signOut();
    expect(await login.hasLogin(), isFalse);
  });

  test('on the web, sign-out renews an expired token, so that the cookie goes too', () async {
    http = FakeHomeHttp(platformCookies: true);
    login = KevinLogin(http: http, authBase: 'https://mail.example.com/kevin', store: store);
    http.on('/kevin/api/auth/login', (_) => FakeHomeHttp.json(200, loginOk));
    http.on('/kevin/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 't2'}));
    http.on('/kevin/api/auth/logout', (_) => FakeHomeHttp.json(401, {}));
    http.on('/kevin/api/auth/logout', (_) => FakeHomeHttp.json(200, {}));
    await login.signIn('a@b.c', 'x');

    await login.signOut();

    expect(http.sent.last.url.path, '/kevin/api/auth/logout');
    expect(http.sent.last.headers['Authorization'], 'Bearer t2');
    expect(await login.hasLogin(), isFalse);
  });

  test('a renewal that ends after a sign-out does not bring the login back', () async {
    store.values
      ..['kevin.signed_in'] = '1'
      ..['kevin.refresh'] = 'refreshToken=r1';
    http.on('/api/auth/refresh', (_) async {
      await login.forget();
      return FakeHomeHttp.json(200, {'token': 't2'}, cookies: {'refreshToken': 'r2'});
    });

    await expectLater(login.renew(), throwsA(isA<SignInAgain>()));
    expect(store.values, isEmpty);
  });

  test('sign-out works away from home', () async {
    store.values
      ..['kevin.signed_in'] = '1'
      ..['kevin.refresh'] = 'refreshToken=r1';
    http.down = true;
    await login.signOut();
    expect(store.values, isEmpty);
  });
}
