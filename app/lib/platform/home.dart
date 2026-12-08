// Everything that talks to home, made once at start and handed to the
// screens: the login, the mail API, the cache and the watch.
//
// Android: the person types Kevin's address at sign-in ("kevin.example.com");
// the mail service is "mail.example.com". The login and the cache are sealed
// in the Keystore.
// Web: the app is served from the mail host, so everything is the page's own
// origin; Kevin's login is at /kevin on it. Nothing is kept on disk.
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import '../data/addresses.dart';
import '../data/home_http.dart';
import '../data/http_mail_api.dart';
import '../data/kevin_login.dart';
import '../data/mail_cache.dart';
import '../data/secret_store.dart';
import 'app_log.dart';
import 'background.dart';
import 'channel.dart';

import 'mail_watch.dart';
import 'notifier.dart';
import 'vault.dart';

class Home {
  Home._({
    required this.http,
    required this.store,
    required this.box,
    required this.notifier,
  });

  /// For tests: a Home over stand-ins, connected to [kevinBase].
  @visibleForTesting
  factory Home.over({
    required HomeHttp http,
    required SecretStore store,
    required SealedBox box,
    required MailNotifier notifier,
    required String kevinBase,
  }) =>
      Home._(http: http, store: store, box: box, notifier: notifier).._connect(kevinBase);

  final HomeHttp http;
  final SecretStore store;
  final SealedBox box;
  final MailNotifier notifier;

  static const _addressKey = 'kevin.address';

  KevinLogin? login;
  HttpMailApi? api;
  MailWatch? watch;

  /// Made once at start.
  static Future<Home> start() async {
    // A build for a server with its own CA bundles it here. Without it the
    // app trusts the public CAs.
    List<int>? ca;
    try {
      ca = (await rootBundle.load('assets/server_ca.crt')).buffer.asUint8List();
    } catch (_) {
      logEvent('home.public_ca');
    }
    final android = onAndroid;
    final home = Home._(
      http: HomeHttp.create(serverCaPem: ca),
      store: android ? const VaultSecretStore() : MemorySecretStore(),
      box: android ? const VaultSealedBox() : MemorySealedBox(),
      notifier: android ? const AndroidNotifier() : const NoNotifier(),
    );
    final kept = await home.store.read(_addressKey);
    if (kIsWeb) {
      home._connect(Uri.base.origin, webAuth: true);
    } else if (kept != null) {
      home._connect(kept);
    }
    return home;
  }

  void _connect(String kevinBase, {bool webAuth = false}) {
    final l = login = KevinLogin(
      http: http,
      authBase: webAuth ? '$kevinBase/kevin' : kevinBase,
      store: store,
    );
    api = HttpMailApi(
      base: webAuth ? kevinBase : mailAddress(kevinBase),
      http: http,
      login: l,
      cache: MailCache(box),
    );
    _newWatch();
  }

  void _newWatch() {
    watch = MailWatch(api: api!, notifier: notifier)
      // The login ran out in the background: end everything here, as a
      // sign-out does, but the server already said no, so no logout call.
      ..onSignedOut = () => unawaited(_endHere());
  }

  /// True once signed in (also from a kept login).
  final signedIn = ValueNotifier<bool>(false);

  /// Check a kept login at start. Away from home it still counts: the
  /// cache shows the inbox, and the login renews when home is back.
  ///
  /// On the web nothing is kept but the browser's httpOnly login cookie, so
  /// one renewal says whether the person is still signed in.
  Future<void> resume() async {
    final l = login;
    if (l == null) return;
    if (kIsWeb) {
      try {
        await l.renew();
        signedIn.value = true;
      } catch (_) {
        signedIn.value = false;
      }
    } else {
      signedIn.value = await l.hasLogin();
    }
    if (signedIn.value) await _afterSignIn();
  }

  /// Sign in. [address] is ignored on the web. Throws SignInFailed (words
  /// to show), NotHome, or FormatException for a bad address.
  Future<void> signIn({String? address, required String email, required String password}) async {
    if (!kIsWeb) {
      final a = kevinAddress(address ?? 'kevin.example.com');
      if (!goodServerAddress(a)) throw const FormatException('Not a home address');
      _connect(a);
      await store.write(_addressKey, a);
    }
    await login!.signIn(email, password);
    logEvent('login.ok');
    signedIn.value = true;
    await _afterSignIn();
  }

  Future<void> _afterSignIn() async {
    // The connection does not wait for the permission question: the person
    // may leave the dialog open, or close the app on it.
    await Background.instance.keepOn();
    await watch?.start();
    unawaited(notifier.ask().catchError((Object _) => false));
  }

  /// Sign out: the login, the cache and the background connection go.
  Future<void> signOut() async {
    await login?.signOut();
    await _endHere();
    logEvent('login.out');
  }

  /// Everything on this device that belongs to the signed-in person goes:
  /// the live connection, the background service (and its "on" setting for
  /// after a restart), the cache, and what the watch remembered.
  Future<void> _endHere() async {
    await watch?.stop();
    await Background.instance.turnOff();
    final cache = api?.cache;
    if (cache != null) {
      await cache.clear();
    } else {
      await box.clear();
    }
    if (api != null) _newWatch();
    signedIn.value = false;
  }
}
