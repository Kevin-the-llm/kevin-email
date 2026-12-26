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
import 'dart:math';

import 'home_http.dart';
import 'login.dart';
import 'mail_api.dart';
import 'secret_store.dart';

/// Why sign-in did not work, in words safe to show.
class SignInFailed implements Exception {
  const SignInFailed(this.message);
  final String message;
  @override
  String toString() => message;
}

class KevinLogin implements Login {
  KevinLogin({
    required this.http,
    required this.authBase,
    required this.store,
    this.now = DateTime.now,
  });

  final HomeHttp http;

  /// Where /api/auth/* lives: "https://kevin.example.com" on Android, and
  /// "https://mail.example.com/kevin" (same origin) on the web.
  final String authBase;
  final SecretStore store;

  /// The time. Tests move it.
  final DateTime Function() now;

  static const _cookieKey = 'kevin.refresh';
  static const _signedInKey = 'kevin.signed_in';
  static const _loginIdKey = 'kevin.login_id';
  static const _cookiePrefix = 'refreshToken=';

  /// Another Kevin app that signs out this one waits 20 seconds at most.
  static const _longestGoodbye = Duration(seconds: 10);

  String? _token;

  /// When [_token] came. It lasts 15 minutes by default.
  DateTime _tokenTime = DateTime.fromMillisecondsSinceEpoch(0);

  /// Two apps that ask at the same time have to get the same id.
  Future<String>? _findingId;

  Future<String>? _renewing;

  /// Bumps on every sign-in and sign-out, so the app can react.
  final changes = StreamController<bool>.broadcast();

  Uri _auth(String path) => Uri.parse('$authBase/api/auth/$path');

  @override
  Future<bool> hasLogin() async => (await store.read(_signedInKey)) == '1';

  /// LibreChat's renewal key, or null when signed out. The web app never sees it.
  Future<String?> renewalKey() async {
    final cookie = await store.read(_cookieKey);
    return cookie?.substring(_cookiePrefix.length);
  }

  /// A random name for this sign-in. The apps that borrow it see from a new one
  /// that somebody signed in again.
  Future<String> loginId() => _findingId ??= _findOrMakeId().whenComplete(() => _findingId = null);

  Future<String> _findOrMakeId() async {
    final keptId = await store.read(_loginIdKey);
    if (keptId != null) return keptId;
    final random = Random.secure();
    final bytes = [for (var i = 0; i < 16; i++) random.nextInt(256)];
    final newId = base64Url.encode(bytes);
    await store.write(_loginIdKey, newId);
    return newId;
  }

  Future<void> _keep(HomeResponse res) async {
    final c = res.cookies['refreshToken'];
    if (c != null && !http.platformCookies) {
      await store.write(_cookieKey, '$_cookiePrefix$c');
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
    _tokenTime = now();
    await store.write(_loginIdKey, null);
    await _keep(res);
    await store.write(_signedInKey, '1');
    changes.add(true);
  }

  @override
  Future<String> token() async => _token ?? await renew();

  /// Get a new token with the renewal key. Calls at the same time share one
  /// renewal: the server replaces the key each time, so a second renewal
  /// with the old key would sign the person out.
  @override
  Future<String> renew() => _renewing ??= _renew().whenComplete(() => _renewing = null);

  Future<String> _renew() async {
    // On the web the flag is not kept across a reload, but the browser's
    // cookie is: try it.
    if (!http.platformCookies && !await hasLogin()) throw const SignInAgain();
    final keyBefore = await renewalKey();
    final res = await http.send('POST', _auth('refresh'),
        headers: {'Accept': 'application/json', ...await _cookieHeader()});
    // The person signed out meanwhile. Keeping the new key would undo that.
    if (await renewalKey() != keyBefore) throw const SignInAgain();
    final json = _json(res.body);
    if (res.status == 200 && json is Map && json['token'] is String) {
      _token = json['token'] as String;
      _tokenTime = now();
      await _keep(res);
      await store.write(_signedInKey, '1');
      return _token!;
    }
    // Only a clear "no" ends the login. A server that is starting or busy
    // (502, 503) is not a reason to sign the person out.
    if (res.status == 200 || res.status == 401 || res.status == 403) {
      await forget();
      throw const SignInAgain();
    }
    throw const NotHome();
  }

  @override
  void tokenRefused(String token) {
    if (_token == token) _token = null;
  }

  /// Another app was refused [refusedToken], which it got earlier. This app's
  /// token can have expired since then too, so only a new one is kept.
  void dropOldToken(String refusedToken) {
    final age = now().difference(_tokenTime);
    if (_token == refusedToken || age > const Duration(minutes: 1)) _token = null;
  }

  @override
  Future<void> forget() async {
    _token = null;
    await store.write(_loginIdKey, null);
    await store.write(_cookieKey, null);
    await store.write(_signedInKey, null);
    changes.add(false);
  }

  /// Sign out here and at the server. On the phone it works with no network
  /// too. On the web only the server can take the browser's cookie away, so
  /// without it this throws [NotHome] and the person is still signed in.
  @override
  Future<void> signOut() async {
    try {
      await _signOutAtServer().timeout(_longestGoodbye, onTimeout: () => throw const NotHome());
    } on NotHome {
      if (http.platformCookies) rethrow;
    } catch (_) {
      // The login had ended already.
    }
    await forget();
  }

  Future<void> _signOutAtServer() async {
    var answer = await _sendLogout(await token());
    if (answer.status == 401 || answer.status == 403) {
      // The token had expired, so the server kept the browser's cookie.
      answer = await _sendLogout(await renew());
    }
    if (answer.status >= 400) throw const NotHome();
  }

  Future<HomeResponse> _sendLogout(String token) async => http.send('POST', _auth('logout'), headers: {
        'Authorization': 'Bearer $token',
        ...await _cookieHeader(),
      });
}
