// Kevin Email. Home (lib/platform/home.dart) holds the Kevin login and the
// client for the mail service; the screens are in ui/.
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'data/fake_mail_api.dart';
import 'platform/app_log.dart';
import 'platform/channel.dart';
import 'platform/crashes.dart';
import 'platform/home.dart';
import 'platform/vault.dart';
import 'ui/app.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  catchCrashes();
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

  @override
  void initState() {
    super.initState();
    widget.home.signedIn.addListener(_startOver);
  }

  @override
  void dispose() {
    widget.home.signedIn.removeListener(_startOver);
    super.dispose();
  }

  void _startOver() {
    if (mounted) setState(() => _generation++);
  }

  /// Signs in at the typed address. A new address means a new client even
  /// when the person was signed in already, so the screens start over here
  /// too, unless they did: a second time would close a menu opened since.
  Future<void> _signIn(String address, String email, String password) async {
    final generationBefore = _generation;
    await widget.home.signIn(address: address, email: email, password: password);
    if (_generation == generationBefore) _startOver();
  }

  /// Opens the inbox with sample mail. Nothing is sent or kept.
  void _startDemo() {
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
    signOut: widget.home.signOut,
    askAddress: !kIsWeb,
    cas: widget.home.cas,
    onPhoneCas: kIsWeb ? null : widget.home.usePhoneCas,
    onlyNeedsYou: kIsWeb ? null : widget.home.onlyNeedsYou,
    // The web app is served from home, so it always has a server.
    onDemo: kIsWeb ? null : _startDemo,
  );
}
