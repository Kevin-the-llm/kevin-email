// Kevin's login: the same account as the Kevin app and kevin-texts
// (LibreChat, like kevin.example.com). The mail service checks the token with
// LibreChat (GET /api/user), so one sign-in covers both.
//
// The password goes to the server once and is never kept. What is kept
// is LibreChat's renewal key (the refreshToken cookie), sealed in the
// Keystore on Android. On the web the browser keeps it as an httpOnly
// cookie of the mail host, so no script can read it.
//
// Ported from kevin-texts' lib/kevin_api.dart (login, _refresh, logout).
import 'dart:async';
import 'dart:convert';

import 'home_http.dart';
import 'mail_api.dart';
import 'secret_store.dart';

/// Why sign-in did not work, in words safe to show.
class SignInFailed implements Exception {
  const SignInFailed(this.message);
  final String message;
  @override
  String toString() => message;
}

class KevinLogin {
  KevinLogin({
    required this.http,
    required this.authBase,
    required this.store,
  });

  final HomeHttp http;

  /// Where /api/auth/* lives: "https://kevin.example.com" on Android, and
  /// "https://mail.example.com/kevin" (same origin) on the web.
  final String authBase;
  final SecretStore store;

  static const _cookieKey = 'kevin.refresh';
  static const _signedInKey = 'kevin.signed_in';

  String? _token;
  Future<String>? _renewing;

  /// Bumps on every sign-in and sign-out, so the app can react.
  final changes = StreamController<bool>.broadcast();

  Uri _auth(String path) => Uri.parse('$authBase/api/auth/$path');

  /// True when a login is kept from before (it may still have expired).
  Future<bool> hasLogin() async => (await store.read(_signedInKey)) == '1';

  Future<void> _keep(HomeResponse res) async {
    final c = res.cookies['refreshToken'];
    if (c != null && !http.platformCookies) {
      await store.write(_cookieKey, 'refreshToken=$c');
    }
  }

  Future<Map<String, String>> _cookieHeader() async {
    if (http.platformCookies) return const {};
    final c = await store.read(_cookieKey);
    return c == null ? const {} : {'Cookie': c};
  }

  static Object? _json(String body) {
    try {
      return jsonDecode(body);
    } on FormatException {
      return null;
    }
  }

  /// Sign in. Throws [SignInFailed] with words for the person, or [NotHome].
  Future<void> signIn(String email, String password) async {
    final res = await http.send('POST', _auth('login'),
        headers: const {'Accept': 'application/json'},
        body: jsonEncode({'email': email.trim(), 'password': password}));
    final json = _json(res.body);
    if (res.status == 429) {
      throw const SignInFailed('Too many tries. Wait five minutes.');
    }
    if (res.status >= 500) {
      throw const SignInFailed('Kevin is busy. Try again in a minute.');
    }
    if (res.status == 200 &&
        json is Map &&
        (json['twoFAPending'] == true || json['tempToken'] != null)) {
      throw const SignInFailed(
          "This account asks for a second code. This app can't do that yet.");
    }
    if (const {400, 401, 404, 422}.contains(res.status)) {
      throw const SignInFailed('Wrong email or password.');
    }
    if (res.status != 200 || json is! Map || json['token'] is! String) {
      throw SignInFailed('Sign-in did not work (code ${res.status}).');
    }
    _token = json['token'] as String;
    await _keep(res);
    await store.write(_signedInKey, '1');
    changes.add(true);
  }

  /// A token to send now. Renews when there is none.
  Future<String> token() async => _token ?? await renew();

  /// Get a new token with the renewal key. Calls at the same time share one
  /// renewal: the server replaces the key each time, so a second renewal
  /// with the old key would sign the person out.
  Future<String> renew() => _renewing ??= _renew().whenComplete(() => _renewing = null);

  Future<String> _renew() async {
    // On the web the flag is not kept across a reload, but the browser's
    // cookie is: try it.
    if (!http.platformCookies && !await hasLogin()) throw const SignInAgain();
    final res = await http.send('POST', _auth('refresh'),
        headers: {'Accept': 'application/json', ...await _cookieHeader()});
    final json = _json(res.body);
    if (res.status == 200 && json is Map && json['token'] is String) {
      _token = json['token'] as String;
      await _keep(res);
      await store.write(_signedInKey, '1');
      return _token!;
    }
    // Only a clear "no" ends the login. A server that is starting or busy
    // (502, 503) is not a reason to sign the person out.
    if (res.status == 200 || res.status == 401 || res.status == 403) {
      await _forget();
      throw const SignInAgain();
    }
    throw const NotHome();
  }

  /// The token was refused by the mail service: drop it so the next call
  /// renews.
  void tokenRefused(String token) {
    if (_token == token) _token = null;
  }

  Future<void> _forget() async {
    _token = null;
    await store.write(_cookieKey, null);
    await store.write(_signedInKey, null);
    changes.add(false);
  }

  /// Sign out here and at the server. On the phone it works with no network
  /// too. On the web only the server can take the browser's cookie away, so
  /// without it this throws [NotHome] and the person is still signed in.
  Future<void> signOut() async {
    try {
      final t = _token ?? await renew();
      final answer = await http.send('POST', _auth('logout'), headers: {
        'Authorization': 'Bearer $t',
        ...await _cookieHeader(),
      }, timeout: const Duration(seconds: 10));
      if (answer.status >= 500) throw const NotHome();
    } on NotHome {
      if (http.platformCookies) rethrow;
    } catch (_) {
      // The login had ended already.
    }
    await _forget();
  }
}
