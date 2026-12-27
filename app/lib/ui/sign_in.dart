// Sign in with the Kevin login, and add a mail account. The screens only
// collect what the person types; Home (lib/platform/home.dart) does the
// signing in and keeps the token in Android Keystore.
import 'package:flutter/material.dart';

import '../data/home_http.dart';
import '../data/kevin_login.dart';
import '../data/mail_api.dart';
import '../data/models.dart';
import '../data/server_cas.dart';
import '../platform/app_log.dart';
import '../platform/google_sign_in.dart';
import 'look.dart';
import 'widgets.dart';

/// Signs in; throws to say it failed (the message is shown). [address] is
/// Kevin's address as typed, or empty when the screen does not ask for it.
typedef SignIn = Future<void> Function(String address, String username, String password);

/// Turns "Trust certificates installed on this phone" on or off, and gives
/// back what the app trusts now.
typedef UsePhoneCas = Future<ServerCas> Function(bool on);

class SignInScreen extends StatefulWidget {
  const SignInScreen({
    super.key,
    required this.onSignIn,
    this.askAddress = false,
    this.cas = const ServerCas(),
    this.onPhoneCas,
    this.onDemo,
    this.notice,
  });
  final SignIn onSignIn;

  /// Something the other Kevin apps on the phone said, or null.
  final String? notice;

  /// Opens the demo with sample mail, no server needed. Null hides the button.
  final VoidCallback? onDemo;

  /// What the connection to home trusts now.
  final ServerCas cas;

  /// Null hides the switch (the web app, where the browser does TLS).
  final UsePhoneCas? onPhoneCas;

  /// The phone app asks where Kevin is. The web app is served from home,
  /// so it already knows.
  final bool askAddress;

  @override
  State<SignInScreen> createState() => _SignInScreenState();
}

class _SignInScreenState extends State<SignInScreen> {
  final _address = TextEditingController();
  final _user = TextEditingController();
  final _pass = TextEditingController();
  bool _busy = false;
  String? _error;
  late ServerCas _cas = widget.cas;
  String? _caError;

  @override
  void dispose() {
    _address.dispose();
    _user.dispose();
    _pass.dispose();
    super.dispose();
  }

  Future<void> _go() async {
    if (widget.askAddress && _address.text.trim().isEmpty) {
      setState(() => _error = "Type Kevin's address, like kevin.example.com.");
      return;
    }
    if (_user.text.trim().isEmpty || _pass.text.isEmpty) {
      setState(() => _error = 'Type your Kevin login and password.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.onSignIn(_address.text.trim(), _user.text.trim(), _pass.text);
    } catch (e) {
      if (mounted) setState(() => _error = _failureWords(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _usePhoneCas(bool on) async {
    String? problem;
    try {
      final cas = await widget.onPhoneCas!(on);
      if (mounted) setState(() => _cas = cas);
    } on PhoneCasRefused {
      problem = "A certificate installed on this phone can't be used, so this stays off.";
      if (mounted) setState(() => _cas = const ServerCas());
    } catch (_) {
      problem = "That didn't work. Try again.";
    }
    if (mounted) setState(() => _caError = problem);
  }

  /// What to tell the person when signing in failed.
  String _failureWords(Object error) {
    if (error is MailRefused) return error.message;
    if (error is SignInFailed) return error.message;
    if (error is FormatException) return "That isn't a Kevin address. It looks like kevin.example.com.";
    if (error is UntrustedServer) {
      return "Kevin's server has a certificate this app doesn't trust. If your home uses its own "
          'certificate, install it on this phone and turn on "Trust certificates installed on this phone" below.';
    }
    if (error is NotHome) return "Kevin can't be reached. Are you at home or on the VPN?";
    return "That didn't work. Check the login and try again.";
  }

  /// What the connection to home trusts, and the switch for the phone's CAs.
  Widget _caSection(MailPalette p) {
    final cas = _cas;
    if (cas.bundled) {
      return Text(
        "This build trusts your home server's own certificate.",
        textAlign: TextAlign.center,
        style: TextStyle(fontSize: 12, color: p.soft),
      );
    }
    final String words;
    if (!cas.phoneCas) {
      words = 'Off: the app trusts the usual public certificates. Turn on if your home server uses '
          'its own certificate and you installed it on this phone.';
    } else if (cas.names.isEmpty) {
      words = "No CA certificate is installed on this phone. Install your home server's CA in "
          "Android's settings, then come back.";
    } else {
      words = 'Kevin Email trusts only: ${cas.names.join(', ')}';
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: Text('Trust certificates installed on this phone', style: TextStyle(color: p.ink)),
          subtitle: Text(words, style: TextStyle(fontSize: 12, color: p.soft)),
          value: cas.phoneCas,
          onChanged: _busy ? null : _usePhoneCas,
        ),
        if (_caError != null)
          Text(_caError!, style: TextStyle(color: p.dangerInk, fontWeight: FontWeight.w700)),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final problem = _error ?? widget.notice;
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: AutofillGroup(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Center(child: KevinOctopus(size: 72)),
                    const SizedBox(height: 16),
                    Text(
                      'Kevin Email',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 28, fontWeight: FontWeight.w800, color: p.ink),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      'Sign in with your Kevin login, the same one as Kevin chat.',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 15, color: p.soft),
                    ),
                    const SizedBox(height: 24),
                    if (widget.askAddress) ...[
                      LabeledField(
                        label: "Kevin's address",
                        hint: 'kevin.example.com',
                        controller: _address,
                        keyboard: TextInputType.url,
                        autofill: const [AutofillHints.url],
                      ),
                      const SizedBox(height: 12),
                    ],
                    LabeledField(label: 'Kevin login', controller: _user, autofill: const [AutofillHints.username]),
                    const SizedBox(height: 12),
                    LabeledField(
                      label: 'Password',
                      controller: _pass,
                      obscure: true,
                      autofill: const [AutofillHints.password],
                      onSubmitted: (_) => _go(),
                    ),
                    if (problem != null) ...[
                      const SizedBox(height: 12),
                      Text(
                        problem,
                        style: TextStyle(color: p.dangerInk, fontWeight: FontWeight.w700),
                      ),
                    ],
                    const SizedBox(height: 20),
                    AccentButton(label: _busy ? 'Signing in…' : 'Sign in', height: 52, onPressed: _busy ? null : _go),
                    if (widget.onDemo != null) ...[
                      const SizedBox(height: 8),
                      TextButton(
                        onPressed: _busy ? null : widget.onDemo,
                        child: const Text('No server yet? Try the demo'),
                      ),
                    ],
                    const SizedBox(height: 16),
                    Text(
                      'Works at home or over the VPN.',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 12, color: p.soft),
                    ),
                    if (widget.onPhoneCas != null) ...[
                      const SizedBox(height: 16),
                      _caSection(p),
                    ],
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// A labelled text field on a white card, as the forms in the designs.
class LabeledField extends StatelessWidget {
  const LabeledField({
    super.key,
    required this.label,
    required this.controller,
    this.obscure = false,
    this.hint,
    this.help,
    this.autofill,
    this.keyboard,
    this.onSubmitted,
  });
  final String label;
  final TextEditingController controller;
  final bool obscure;
  final String? hint, help;
  final Iterable<String>? autofill;
  final TextInputType? keyboard;
  final ValueChanged<String>? onSubmitted;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          controller: controller,
          obscureText: obscure,
          autofillHints: autofill,
          keyboardType: keyboard,
          onSubmitted: onSubmitted,
          autocorrect: false,
          enableSuggestions: !obscure,
          style: TextStyle(fontSize: 16, color: p.ink),
          decoration: InputDecoration(
            labelText: label,
            hintText: hint,
            filled: true,
            fillColor: p.card,
            labelStyle: TextStyle(color: p.soft, fontWeight: FontWeight.w700),
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(16),
              borderSide: BorderSide(color: p.edge),
            ),
            enabledBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(16),
              borderSide: BorderSide(color: p.edge),
            ),
            focusedBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(16),
              borderSide: BorderSide(color: p.accent, width: 2),
            ),
          ),
        ),
        if (help != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(4, 4, 4, 0),
            child: Text(help!, style: TextStyle(fontSize: 12, color: p.soft)),
          ),
      ],
    );
  }
}

class AddAccountScreen extends StatefulWidget {
  const AddAccountScreen({super.key, required this.api});
  final MailApi api;

  @override
  State<AddAccountScreen> createState() => _AddAccountScreenState();
}

class _AddAccountScreenState extends State<AddAccountScreen> {
  ProviderKind _kind = ProviderKind.gmail;
  final _email = TextEditingController();
  final _name = TextEditingController();
  final _password = TextEditingController();
  final _imapHost = TextEditingController();
  final _imapPort = TextEditingController(text: '993');
  final _smtpHost = TextEditingController();
  final _smtpPort = TextEditingController(text: '465');
  bool _busy = false;
  String? _error;

  /// Whether [_error] is about Google's sign-in, so it shows beside that button.
  bool _errorIsGoogles = false;

  /// The server's client at Google, or null while Google's sign-in can't be used.
  String? _googleClientId;

  @override
  void initState() {
    super.initState();
    if (googleSignIn.isOffered) _findGoogleClient();
  }

  /// Without an answer the screen offers the app password only.
  Future<void> _findGoogleClient() async {
    try {
      final clientId = await widget.api.googleClientId();
      if (mounted) setState(() => _googleClientId = clientId);
    } on Exception {
      logEvent('google.no_client');
    }
  }

  @override
  void dispose() {
    for (final c in [_email, _name, _password, _imapHost, _imapPort, _smtpHost, _smtpPort]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _add() async {
    _errorIsGoogles = false;
    final email = _email.text.trim();
    if (!email.contains('@') || _password.text.isEmpty) {
      setState(() => _error = 'Type the email address and its app password.');
      return;
    }
    if (_kind == ProviderKind.imap && (_imapHost.text.trim().isEmpty || _smtpHost.text.trim().isEmpty)) {
      setState(() => _error = 'Type the IMAP and SMTP servers. Your provider lists them in its help pages.');
      return;
    }
    final create = AccountCreate(
      kind: _kind,
      email: email,
      displayName: _name.text.trim().isEmpty ? email : _name.text.trim(),
      username: email,
      password: _password.text,
      imapHost: _kind == ProviderKind.imap ? _imapHost.text.trim() : null,
      imapPort: int.tryParse(_imapPort.text) ?? 993,
      smtpHost: _kind == ProviderKind.imap ? _smtpHost.text.trim() : null,
      smtpPort: int.tryParse(_smtpPort.text) ?? 465,
    );
    await _closeWith(() => widget.api.addAccount(create));
  }

  Future<void> _signInWithGoogle() async {
    _errorIsGoogles = true;
    await _closeWith(() async {
      final code = await googleSignIn.askForCode(_googleClientId!);
      if (code == null) return null;
      final name = _name.text.trim();
      return widget.api.addGoogleAccount(code, displayName: name.isEmpty ? null : name);
    });
  }

  /// Closes the screen with the account that [add] gives, or shows why it failed.
  /// Null means that the person changed their mind.
  Future<void> _closeWith(Future<Account?> Function() add) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final account = await add();
      if (mounted && account != null) Navigator.of(context).pop(account);
    } on MailRefused catch (e) {
      if (mounted) setState(() => _error = e.message);
    } on GoogleSignInFailed {
      if (mounted) {
        setState(() => _error = "Google's sign-in didn't work on this phone. Try again, or use an app password.");
      }
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {
      if (mounted) setState(() => _error = "Can't reach home right now. Try again in a moment.");
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// Why the last try failed, or nothing.
  List<Widget> _errorWords(MailPalette p) {
    final error = _error;
    if (error == null) return const [];
    return [
      const SizedBox(height: 12),
      Text(
        error,
        style: TextStyle(color: p.dangerInk, fontWeight: FontWeight.w700),
      ),
    ];
  }

  /// Google's sign-in, above the form for an app password.
  List<Widget> _googleChoice(MailPalette p) => [
    AccentButton(
      label: 'Sign in with Google',
      height: 52,
      onPressed: _busy ? null : _signInWithGoogle,
    ),
    if (_errorIsGoogles) ..._errorWords(p),
    const SizedBox(height: 8),
    Text(
      'Kevin Email never sees your Google password. Google also asks to share your contacts, which is '
      'optional: they are suggested when you fill in To. An account that is here already keeps its mail.',
      style: TextStyle(fontSize: 13, height: 1.4, color: p.soft),
    ),
    const SizedBox(height: 24),
    Text(
      'Or use an app password',
      style: TextStyle(fontWeight: FontWeight.w800, color: p.ink),
    ),
    const SizedBox(height: 12),
  ];

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Scaffold(
      appBar: AppBar(title: const Text('Add an account')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
          children: [
            SegmentedButton<ProviderKind>(
              showSelectedIcon: false,
              segments: const [
                ButtonSegment(value: ProviderKind.gmail, label: Text('Gmail')),
                ButtonSegment(value: ProviderKind.imap, label: Text('Other IMAP')),
              ],
              selected: {_kind},
              onSelectionChanged: (v) => setState(() => _kind = v.first),
            ),
            const SizedBox(height: 16),
            if (_kind == ProviderKind.gmail && _googleClientId != null) ..._googleChoice(p),
            LabeledField(
              label: 'Email address',
              controller: _email,
              keyboard: TextInputType.emailAddress,
              autofill: const [AutofillHints.email],
            ),
            const SizedBox(height: 12),
            LabeledField(label: 'Name in the app', controller: _name, hint: "Alex's Gmail"),
            const SizedBox(height: 12),
            LabeledField(
              label: 'App password',
              controller: _password,
              obscure: true,
              help: _kind == ProviderKind.gmail
                  ? 'Make one at myaccount.google.com/apppasswords. Not your Google password.'
                  : 'An app password from your provider, if it has them.',
            ),
            if (_kind == ProviderKind.imap) ...[
              const SizedBox(height: 12),
              Row(
                children: [
                  Expanded(
                    flex: 3,
                    child: LabeledField(label: 'IMAP server', controller: _imapHost, hint: 'imap.example.com'),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: LabeledField(label: 'Port', controller: _imapPort, keyboard: TextInputType.number),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              Row(
                children: [
                  Expanded(
                    flex: 3,
                    child: LabeledField(label: 'SMTP server', controller: _smtpHost, hint: 'smtp.example.com'),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: LabeledField(label: 'Port', controller: _smtpPort, keyboard: TextInputType.number),
                  ),
                ],
              ),
            ],
            const SizedBox(height: 16),
            KevinCard(
              margin: EdgeInsets.zero,
              child: Text(
                'The password is stored encrypted on your home server and never shown again. Kevin reads this mail only on your home server.',
                style: TextStyle(fontSize: 13, height: 1.4, color: p.chipInk, fontWeight: FontWeight.w600),
              ),
            ),
            if (!_errorIsGoogles) ..._errorWords(p),
            const SizedBox(height: 20),
            AccentButton(
              label: _busy ? 'Checking the login…' : 'Add account',
              height: 52,
              onPressed: _busy ? null : _add,
            ),
          ],
        ),
      ),
    );
  }
}
