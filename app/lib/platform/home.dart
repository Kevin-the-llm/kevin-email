// Everything that talks to home, made once at start and handed to the
// screens: the login, the mail API, the cache and the watch.
//
// Android: the person types Kevin's address at sign-in ("kevin.example.com");
// Kevin's server lists where the mail service is. The login and the cache
// are sealed in the Keystore.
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
import '../data/server_cas.dart';
import 'app_log.dart';
import 'background.dart';
import 'channel.dart';

import 'mail_watch.dart';
import 'notification_actions.dart';
import 'notifier.dart';
import 'server_ca.dart';
import 'vault.dart';

class Home {
  Home._({
    required this.http,
    required this.store,
    required this.box,
    required this.notifier,
    this.cas = const ServerCas(),
    this.bundledCa,
  }) {
    onlyNeedsYou.addListener(_useNotifyChoice);
  }

  /// For tests: a Home over stand-ins, connected to [kevinBase].
  @visibleForTesting
  factory Home.over({
    required HomeHttp http,
    required SecretStore store,
    required SealedBox box,
    required MailNotifier notifier,
    required String kevinBase,
    required String mailBase,
  }) =>
      Home._(http: http, store: store, box: box, notifier: notifier).._connect(kevinBase, mailBase: mailBase);

  /// Made again when the person changes which CAs to trust ([usePhoneCas]).
  HomeHttp http;
  final SecretStore store;
  final SealedBox box;
  final MailNotifier notifier;

  /// What the connection to home trusts, shown on the sign-in screen.
  ServerCas cas;

  /// The CA the build bundles (assets/server_ca.crt), which always wins.
  final List<int>? bundledCa;

  static const _addressKey = 'kevin.address';
  static const _mailAddressKey = 'mail.address';
  static const _onlyNeedsYouKey = 'notify.only_needs_you';

  /// The phone's notification choice: ring only for mail that needs the
  /// person, instead of every new Inbox mail. Settings changes it.
  final onlyNeedsYou = ValueNotifier<bool>(false);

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
    var cas = await _startingCas(bundledCa: ca, android: android);
    var http = _tryHttp(cas.trustedPem(ca));
    if (http == null) {
      // A phone CA that Dart's TLS refuses must not stop the app at every
      // start: fall back to the public CAs and turn the switch off.
      logEvent('home.phone_cas_refused');
      cas = await _turnPhoneCasOff();
      http = HomeHttp.create(serverCaPem: ca);
    }
    final home = Home._(
      http: http,
      store: android ? const VaultSecretStore() : MemorySecretStore(),
      box: android ? const VaultSealedBox() : MemorySealedBox(),
      notifier: android ? const AndroidNotifier() : const NoNotifier(),
      cas: cas,
      bundledCa: ca,
    );
    home.onlyNeedsYou.value = await home.store.read(_onlyNeedsYouKey) == 'true';
    final kept = await home.store.read(_addressKey);
    if (kIsWeb) {
      home._connect(Uri.base.origin, webAuth: true);
    } else if (kept != null) {
      await home._connectToKept(kept);
    }
    return home;
  }

  /// A bundled CA wins. Else, on Android, the phone's CAs if the person
  /// turned them on; if they can't be read, the public CAs.
  static Future<ServerCas> _startingCas({List<int>? bundledCa, required bool android}) async {
    if (bundledCa != null) return const ServerCas(bundled: true);
    if (!android) return const ServerCas();
    try {
      return await readPhoneCas();
    } catch (_) {
      logEvent('home.phone_cas_unread');
      return const ServerCas();
    }
  }

  /// A connection that trusts [pem], or null when Dart's TLS refuses one of
  /// its certificates.
  static HomeHttp? _tryHttp(List<int>? pem) {
    try {
      return HomeHttp.create(serverCaPem: pem);
    } catch (_) {
      return null;
    }
  }

  /// Turns the switch off, as far as Android lets it.
  static Future<ServerCas> _turnPhoneCasOff() async {
    try {
      await setPhoneCas(false);
    } catch (_) {
      logEvent('home.phone_cas_unsaved');
    }
    return const ServerCas();
  }

  /// Trust the CA certificates installed on the phone, or stop. The next
  /// sign-in connects with the new trust. Does nothing with a bundled CA.
  /// Throws PhoneCasRefused, with the switch off again, when Dart's TLS
  /// refuses one of the phone's certificates.
  Future<ServerCas> usePhoneCas(bool on) async {
    if (bundledCa != null) return cas;
    final wanted = await setPhoneCas(on);
    final newHttp = _tryHttp(wanted.trustedPem(null));
    if (newHttp == null) {
      logEvent('home.phone_cas_refused');
      await _turnPhoneCasOff();
      throw const PhoneCasRefused();
    }
    cas = wanted;
    http = newHttp;
    logEvent(on ? 'home.phone_cas_on' : 'home.phone_cas_off');
    return cas;
  }

  /// Connect with the addresses kept from the last sign-in. An install from
  /// before the server list kept no mail address: it asks Kevin's server
  /// once, and if that fails the person signs in again when at home.
  Future<void> _connectToKept(String kevinBase) async {
    var mailBase = await store.read(_mailAddressKey);
    if (mailBase == null) {
      try {
        mailBase = await _findMail(kevinBase);
      } on NotHome {
        logEvent('home.no_server_list');
      }
      if (mailBase == null) return;
      await store.write(_mailAddressKey, mailBase);
    }
    _connect(kevinBase, mailBase: mailBase);
  }

  /// The mail service Kevin's server lists, or null if it lists none.
  Future<String?> _findMail(String kevinBase) async {
    final res = await http.send('GET', Uri.parse('$kevinBase$serverListPath'));
    if (res.status != 200) return null;
    return listedMailAddress(res.body);
  }

  /// [mailBase] is needed everywhere but on the web, where the page's own
  /// origin is the mail service.
  void _connect(String kevinBase, {String? mailBase, bool webAuth = false}) {
    final l = login = KevinLogin(
      http: http,
      authBase: webAuth ? '$kevinBase/kevin' : kevinBase,
      store: store,
    );
    api = HttpMailApi(
      base: webAuth ? kevinBase : mailBase!,
      http: http,
      login: l,
      cache: MailCache(box),
    );
    _newWatch();
    _answerNotificationButtons();
  }

  /// Notification buttons work from here on, also before the login is
  /// checked: an expired one gets "Sign in again" instead of no answer.
  void _answerNotificationButtons() {
    final actions = NotificationActions(api: api!, notifier: notifier);
    Background.instance.onNotificationAction = actions.handle;
    unawaited(Background.instance.actionsReady().catchError((Object _) {
      logEvent('home.actions_not_ready');
    }));
  }

  void _newWatch() {
    watch = MailWatch(api: api!, notifier: notifier)
      ..onlyNeedsYou = onlyNeedsYou.value
      // The login ran out in the background: end everything here, as a
      // sign-out does, but the server already said no, so no logout call.
      ..onSignedOut = () => unawaited(_endHere());
  }

  /// Gives the watch the new choice and keeps it on this phone.
  void _useNotifyChoice() {
    watch?.onlyNeedsYou = onlyNeedsYou.value;
    unawaited(_keepNotifyChoice(onlyNeedsYou.value));
  }

  Future<void> _keepNotifyChoice(bool only) async {
    try {
      await store.write(_onlyNeedsYouKey, only ? 'true' : null);
    } catch (_) {
      logEvent('home.notify_choice_unsaved');
    }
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
      final mailBase = await _findMail(a);
      if (mailBase == null) throw const SignInFailed('This Kevin server lists no mail service.');
      _connect(a, mailBase: mailBase);
      await store.write(_addressKey, a);
      await store.write(_mailAddressKey, mailBase);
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

  /// Sign out: the login, the cache, the notifications and the background
  /// connection go. Throws NotHome on the web when home can't be reached.
  Future<void> signOut() async {
    await login?.signOut();
    await _endHere();
    await notifier.cancelAll();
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
