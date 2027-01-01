// Kevin Email. Home (lib/platform/home.dart) holds the Kevin login and the
// client for the mail service; the screens are in ui/.
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:kevin_shared_login/kevin_shared_login.dart';

import 'data/fake_mail_api.dart';
import 'platform/app_log.dart';
import 'platform/channel.dart';
import 'platform/crashes.dart';
import 'platform/emails_to_open.dart';
import 'platform/home.dart';
import 'platform/phone_contacts.dart';
import 'platform/vault.dart';
import 'ui/app.dart';
import 'ui/settings.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  catchCrashes();
  // Before the first screen, because Flutter changes the page's address then.
  emailsToOpen = onAndroid ? const AndroidEmailsToOpen() : AddressEmailsToOpen(Uri.base);
  if (onAndroid) {
    await AppLog.instance.keepIn(const VaultSealedBox());
    await takeAndroidCrashNotes();
  }
  logEvent('app.started');
  final home = await Home.start();
  // A kept login opens straight on the inbox, with no sign-in screen first.
  await home.resume();
  runApp(KevinMailApp(home: home));
}

class KevinMailApp extends StatefulWidget {
  const KevinMailApp({super.key, required this.home});
  final Home home;

  @override
  State<KevinMailApp> createState() => _KevinMailAppState();
}

class _KevinMailAppState extends State<KevinMailApp> {
  /// Goes up whenever the login or the server changes, so the screens
  /// start over on the new state instead of keeping the old client.
  int _generation = 0;

  /// The demo's sample mail, while the person tries the app without a
  /// server. Kept in memory only, so the next start shows sign-in again.
  FakeMailApi? _demo;

  /// Asking the other Kevin apps for a login. True when this app then opened.
  Future<bool>? _borrowing;

  /// What the sign-in screen says about the other Kevin apps.
  String? _signInNotice;

  /// True from the start until the other apps have answered for the first time.
  late bool _isFirstLook = _sharedLogin != null && !widget.home.signedIn.value;

  /// Meanwhile another app can still have a login, which must not come back.
  bool _isSigningOut = false;

  /// False while the phone runs this without a screen.
  bool _isVisible = false;

  late final AppLifecycleListener _lifecycle;

  SharedLogin? get _sharedLogin => widget.home.sharedLogin;

  @override
  void initState() {
    super.initState();
    widget.home.signedIn.addListener(_onSignedInChange);
    _lifecycle = AppLifecycleListener(onStateChange: _changeVisibility);
    unawaited(_sharedLogin?.startLending(_makeLender()));
    final state = WidgetsBinding.instance.lifecycleState;
    if (state != null) _changeVisibility(state);
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    widget.home.signedIn.removeListener(_onSignedInChange);
    super.dispose();
  }

  void _changeVisibility(AppLifecycleState state) {
    final wasVisible = _isVisible;
    _isVisible = state == AppLifecycleState.resumed || state == AppLifecycleState.inactive;
    if (_isVisible && !wasVisible) _lookForLogin();
  }

  void _onSignedInChange() {
    _startOver();
    // The login ran out. Another Kevin app may have a newer one.
    if (!widget.home.signedIn.value) _lookForLogin();
  }

  /// Opens the inbox with the login of another Kevin app, if there is one. Only
  /// while the person looks at the app: after a sign-out of all the apps, one
  /// in the background must not find a login that is about to end.
  void _lookForLogin() {
    if (_sharedLogin == null || _demo != null) return;
    if (!_isVisible || _isSigningOut || _borrowing != null) return;
    _borrowing = _borrowLogin().whenComplete(() => _borrowing = null);
  }

  Future<bool> _borrowLogin() async {
    final result = await widget.home.borrowLogin();
    if (!mounted) return false;
    setState(() {
      _isFirstLook = false;
      _signInNotice = _wordsForBorrowing(result);
    });
    return result == BorrowResult.borrowed;
  }

  String? _wordsForBorrowing(BorrowResult result) => switch (result) {
    BorrowResult.borrowed || BorrowResult.nothing => null,
    BorrowResult.notHome =>
      "You are signed in to another Kevin app, but Kevin can't be reached. Are you at home or on "
          'the VPN?',
    BorrowResult.notAllowed =>
      "The account of your other Kevin apps can't use Kevin Email. Sign in with another one.",
  };

  /// How this app answers the other Kevin apps. Mail is never changed without a
  /// connection, so nothing waits here.
  LoginLender _makeLender() => LoginLender(
    lend: widget.home.lendLogin,
    countWaitingChanges: () async => 0,
    signOut: _signOutForOtherApp,
  );

  Future<void> _signOutForOtherApp() async {
    await _borrowing;
    if (!await widget.home.hasLogin()) return;
    _isSigningOut = true;
    try {
      await widget.home.signOut();
    } finally {
      _isSigningOut = false;
    }
  }

  /// Signs out this app and the other Kevin apps on the phone.
  Future<void> _signOut() async {
    var stillSignedIn = const <String>[];
    _isSigningOut = true;
    try {
      // On the web this fails when home can't be reached.
      await widget.home.signOut();
      stillSignedIn = await _sharedLogin?.signOutOthers() ?? const [];
    } finally {
      _isSigningOut = false;
    }
    if (stillSignedIn.isEmpty || !mounted) return;
    setState(() => _signInNotice = 'Another Kevin app did not answer. Open it to sign out there too.');
  }

  void _startOver() {
    if (mounted) setState(() => _generation++);
  }

  /// Signs in at the typed address. A new address means a new client even
  /// when the person was signed in already, so the screens start over here
  /// too, unless they did: a second time would close a menu opened since.
  Future<void> _signIn(String address, String email, String password) async {
    // Two logins at the same time would mix up whose mail is kept.
    final hasBorrowed = await _borrowing ?? false;
    if (hasBorrowed) return;
    final generationBefore = _generation;
    await widget.home.signIn(address: address, email: email, password: password);
    if (_generation == generationBefore) _startOver();
  }

  /// Opens the inbox with sample mail. Nothing is sent or kept.
  void _startDemo() {
    phoneContacts = const NoPhoneContacts();
    setState(() {
      _demo = FakeMailApi();
      _generation++;
    });
  }

  @override
  Widget build(BuildContext context) {
    final demo = _demo;
    if (demo != null) {
      return MailApp(key: ValueKey(_generation), api: demo);
    }
    return _homeApp();
  }

  /// The app connected to home, or its sign-in screen.
  Widget _homeApp() => MailApp(
    key: ValueKey(_generation),
    api: widget.home.api,
    signedIn: widget.home.signedIn.value,
    signIn: _signIn,
    signOut: SignOut(_signOut, countOtherWaitingChanges: _sharedLogin?.countOtherWaitingChanges),
    signInNotice: _signInNotice,
    isLookingForLogin: _isFirstLook,
    askAddress: !kIsWeb,
    cas: widget.home.cas,
    onPhoneCas: kIsWeb ? null : widget.home.usePhoneCas,
    onlyNeedsYou: kIsWeb ? null : widget.home.onlyNeedsYou,
    // The web app is served from home, so it always has a server.
    onDemo: kIsWeb ? null : _startDemo,
  );
}
