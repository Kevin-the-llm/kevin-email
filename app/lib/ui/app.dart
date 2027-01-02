// The app's frame: theme from Settings, the sign-in gate, and the switch
// between the phone screens and the three-pane web layout.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import '../data/server_cas.dart';
import 'compose.dart';
import 'current_settings.dart';
import 'debug_log.dart';
import 'inbox.dart';
import 'labels.dart';
import 'look.dart';
import 'notification_receiver.dart';
import 'scheduled.dart';
import 'search.dart';
import 'settings.dart';
import 'share_receiver.dart';
import 'sign_in.dart';
import 'spam.dart';
import 'subscriptions.dart';
import 'thread.dart';
import 'web.dart';
import 'widgets.dart';

/// Wider than this gets the three-pane layout.
const wideLayoutWidth = 1000.0;

class MailApp extends StatefulWidget {
  const MailApp({
    super.key,
    required this.api,
    this.signIn,
    this.signOut,
    this.signedIn = true,
    this.askAddress = false,
    this.cas = const ServerCas(),
    this.onPhoneCas,
    this.onlyNeedsYou,
    this.onDemo,
    this.signInNotice,
    this.isLookingForLogin = false,
  });

  /// Null until the phone app knows where home is, so only when signed out.
  final MailApi? api;

  /// the Kevin login. Without it the sign-in screen just retries.
  final SignIn? signIn;

  /// Ends the login on this device. Null in the demo, which has none.
  final SignOut? signOut;
  final bool signedIn;

  /// The sign-in screen asks for Kevin's address (the phone app).
  final bool askAddress;

  /// What the connection to home trusts, and the switch for the phone's
  /// CAs (null on the web).
  final ServerCas cas;
  final UsePhoneCas? onPhoneCas;

  /// The phone's "only mail that needs me" notification choice (null on
  /// the web, which shows no notifications).
  final ValueNotifier<bool>? onlyNeedsYou;

  /// Shows "Try the demo" on the sign-in screen (the phone app).
  final VoidCallback? onDemo;

  /// What the sign-in screen says about the other Kevin apps on the phone.
  final String? signInNotice;

  /// True until the other Kevin apps have answered for the first time. The
  /// sign-in screen would only flash by.
  final bool isLookingForLogin;

  @override
  State<MailApp> createState() => _MailAppState();
}

class _MailAppState extends State<MailApp> {
  ThemeMode _mode = ThemeMode.system;
  Settings? _settings;
  final _navigator = GlobalKey<NavigatorState>();
  late bool _signedIn = widget.signedIn;

  @override
  void initState() {
    super.initState();
    if (_signedIn) {
      _loadTheme();
      _askAboutCrashLater();
    }
  }

  /// After the first frame, so the dialog has a screen to sit on.
  void _askAboutCrashLater() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final api = widget.api;
      final navigatorContext = _navigator.currentContext;
      if (api == null || navigatorContext == null) return;
      offerCrashReport(navigatorContext, api);
    });
  }

  Future<void> _loadTheme() async {
    final api = widget.api;
    if (api == null) return;
    try {
      _applySettings(await api.settings());
    } on SignInAgain {
      if (mounted) setState(() => _signedIn = false);
    } catch (_) {
      // Keep the system theme when home can't be reached.
    }
  }

  void _applySettings(Settings s) {
    if (!mounted) return;
    setState(() {
      _settings = s;
      _mode = switch (s.theme) {
        'light' => ThemeMode.light,
        'dark' => ThemeMode.dark,
        _ => ThemeMode.system,
      };
    });
  }

  Future<void> _signIn(String address, String user, String password) async {
    await widget.signIn?.call(address, user, password);
    if (!mounted) return;
    setState(() => _signedIn = true);
    _loadTheme();
    _askAboutCrashLater();
  }

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'Kevin Email',
    navigatorKey: _navigator,
    debugShowCheckedModeBanner: false,
    theme: mailTheme(Brightness.light),
    darkTheme: mailTheme(Brightness.dark),
    themeMode: _mode,
    builder: (context, child) => SignInNeeded(
      onSignInNeeded: () {
        if (!_signedIn) return;
        // Close Thread, Compose and the rest, so sign-in isn't hidden under them.
        _navigator.currentState?.popUntil((r) => r.isFirst);
        setState(() => _signedIn = false);
      },
      child: CurrentSettings(settings: _settings, child: child!),
    ),
    home: _firstScreen(),
  );

  Widget _firstScreen() {
    if (_signedIn && widget.api != null) {
      return ShareReceiver(
        api: widget.api!,
        child: NotificationReceiver(
          api: widget.api!,
          child: MailHome(
            api: widget.api!,
            onSettings: _applySettings,
            onlyNeedsYou: widget.onlyNeedsYou,
            onSignOut: widget.signOut,
          ),
        ),
      );
    }
    if (widget.isLookingForLogin) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    return SignInScreen(
      onSignIn: _signIn,
      askAddress: widget.askAddress,
      cas: widget.cas,
      onPhoneCas: widget.onPhoneCas,
      onDemo: widget.onDemo,
      notice: widget.signInNotice,
    );
  }
}

class MailHome extends StatelessWidget {
  const MailHome({super.key, required this.api, this.onSettings, this.onlyNeedsYou, this.onSignOut});
  final MailApi api;
  final ValueChanged<Settings>? onSettings;
  final ValueNotifier<bool>? onlyNeedsYou;
  final SignOut? onSignOut;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) => box.maxWidth >= wideLayoutWidth
        ? WebLayout(api: api, onSettings: onSettings, onlyNeedsYou: onlyNeedsYou, onSignOut: onSignOut)
        : InboxScreen(api: api, onSettings: onSettings, onlyNeedsYou: onlyNeedsYou, onSignOut: onSignOut),
  );
}

/// The phone inbox: search pill, view chips, the list, and Compose.
class InboxScreen extends StatefulWidget {
  const InboxScreen({super.key, required this.api, this.onSettings, this.onlyNeedsYou, this.onSignOut});
  final MailApi api;
  final ValueChanged<Settings>? onSettings;
  final ValueNotifier<bool>? onlyNeedsYou;
  final SignOut? onSignOut;

  @override
  State<InboxScreen> createState() => _InboxScreenState();
}

class _InboxScreenState extends State<InboxScreen> {
  MailView _view = MailView.forYou;

  /// Open instead of [_view].
  MailLabel? _label;
  Map<String, List<String>> _labels = const {};
  final _scaffold = GlobalKey<ScaffoldState>();
  final _list = GlobalKey<InboxListState>();
  String _initial = '';

  @override
  void initState() {
    super.initState();
    _loadMe();
    _loadLabels();
  }

  Future<void> _loadLabels() async {
    final labels = await readLabels(widget.api);
    if (mounted && labels.isNotEmpty) setState(() => _labels = labels);
  }

  Future<void> _loadMe() async {
    try {
      final me = await widget.api.me();
      if (mounted) setState(() => _initial = me.name.isEmpty ? '' : me.name.characters.first.toUpperCase());
    } catch (_) {}
  }

  Future<void> _push(Widget screen) async {
    await Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => screen));
    _list.currentState?.reload();
    _loadLabels();
  }

  /// A draft opens for writing, any other mail for reading.
  Future<void> _open(ThreadSummary t) async {
    if (_view == MailView.drafts && _label == null) {
      final thread = await guarded(context, () => widget.api.thread(t.id));
      if (thread == null || !mounted) return;
      final seed = ComposeSeed.draft(thread);
      if (seed != null) {
        await _push(ComposeScreen(api: widget.api, seed: seed));
        return;
      }
    }
    await _push(
      ThreadScreen(api: widget.api, threadId: t.id, summary: t, inTrash: _view == MailView.trash && _label == null),
    );
  }

  void _openSettings() {
    _push(
      SettingsScreen(
        api: widget.api,
        onSettings: widget.onSettings,
        onlyNeedsYou: widget.onlyNeedsYou,
        onSignOut: widget.onSignOut,
      ),
    );
  }

  void _choose(MailView v) {
    Navigator.of(context).maybePop(); // the drawer
    if (v == MailView.kevinSpam) {
      _push(SpamScreen(api: widget.api));
    } else if (v == MailView.scheduled) {
      _push(ScheduledScreen(api: widget.api));
    } else {
      _show(v);
    }
  }

  void _show(MailView view) => setState(() {
    _view = view;
    _label = null;
  });

  Widget _drawerTitle(MailPalette p) => Padding(
    padding: const EdgeInsets.fromLTRB(20, 16, 20, 12),
    child: Row(
      children: [
        const KevinOctopus(size: 32),
        const SizedBox(width: 10),
        Text(
          'Kevin Email',
          style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: p.ink),
        ),
      ],
    ),
  );

  Widget _drawerItem(MailView view) => ListTile(
    selected: view == _view && _label == null,
    selectedColor: context.mail.accent,
    title: Text(viewName(view), style: const TextStyle(fontWeight: FontWeight.w700)),
    onTap: () => _choose(view),
  );

  Widget _drawerLabel(MailLabel label) => ListTile(
    selected: label == _label,
    selectedColor: context.mail.accent,
    leading: const Icon(Icons.label_outline),
    title: Text(
      label.name,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: const TextStyle(fontWeight: FontWeight.w700),
    ),
    onTap: () {
      Navigator.of(context).maybePop(); // the drawer
      setState(() => _label = label);
    },
  );

  List<Widget> _drawerItems(MailPalette p) => [
    _drawerTitle(p),
    for (final view in MailView.values) _drawerItem(view),
    ListTile(
      title: const Text('Subscriptions', style: TextStyle(fontWeight: FontWeight.w700)),
      onTap: () {
        Navigator.of(context).pop(); // the drawer
        _push(SubscriptionsScreen(api: widget.api));
      },
    ),
    if (_labels.values.any((names) => names.isNotEmpty)) const SectionTitle('Labels'),
    for (final account in _labels.entries)
      for (final name in account.value) _drawerLabel(MailLabel(accountId: account.key, name: name)),
  ];

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Scaffold(
      key: _scaffold,
      drawer: Drawer(
        child: SafeArea(
          child: Column(
            children: [
              Expanded(child: ListView(children: _drawerItems(p))),
              const Divider(height: 1),
              ListTile(
                leading: const Icon(Icons.settings_outlined),
                title: const Text('Settings', style: TextStyle(fontWeight: FontWeight.w700)),
                onTap: () {
                  Navigator.of(context).pop();
                  _openSettings();
                },
              ),
            ],
          ),
        ),
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _push(ComposeScreen(api: widget.api)),
        backgroundColor: p.accent,
        foregroundColor: p.onAccent,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        icon: const Icon(Icons.edit_outlined),
        label: const Text('Compose', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
      ),
      body: SafeArea(
        child: Column(
          children: [
            Container(
              margin: const EdgeInsets.fromLTRB(12, 14, 12, 0),
              height: 52,
              padding: const EdgeInsets.symmetric(horizontal: 6),
              decoration: BoxDecoration(
                color: p.card,
                border: Border.all(color: p.edge),
                borderRadius: BorderRadius.circular(99),
              ),
              child: Row(
                children: [
                  IconButton(
                    tooltip: 'Open menu',
                    icon: const Icon(Icons.menu),
                    onPressed: () => _scaffold.currentState?.openDrawer(),
                  ),
                  Expanded(
                    child: Semantics(
                      button: true,
                      child: InkWell(
                        onTap: () => _push(SearchScreen(api: widget.api)),
                        child: SizedBox(
                          height: 48,
                          child: Align(
                            alignment: Alignment.centerLeft,
                            child: Text('Search or ask your inbox', style: TextStyle(fontSize: 15, color: p.soft)),
                          ),
                        ),
                      ),
                    ),
                  ),
                  Tooltip(
                    message: 'Account and settings',
                    child: InkWell(
                      customBorder: const CircleBorder(),
                      onTap: () => _openSettings(),
                      child: Container(
                        width: 48,
                        height: 48,
                        alignment: Alignment.center,
                        child: Container(
                          width: 36,
                          height: 36,
                          alignment: Alignment.center,
                          decoration: BoxDecoration(color: p.tint, shape: BoxShape.circle),
                          child: _initial.isEmpty
                              ? Icon(Icons.person_outline, size: 20, color: p.chipInk)
                              : Text(
                                  _initial,
                                  style: TextStyle(fontWeight: FontWeight.w800, color: p.chipInk),
                                ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
            ViewChips(view: _view, label: _label, onChanged: _show),
            Expanded(
              child: InboxList(
                key: _list,
                api: widget.api,
                view: _view,
                label: _label,
                labels: _labels,
                onLabelsChanged: _loadLabels,
                onOpen: _open,
                onCompose: (seed) => _push(ComposeScreen(api: widget.api, seed: seed)),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
