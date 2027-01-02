// Settings: mail accounts, Kevin's switches, the briefing time, the
// "Secure" connection row, theme, Send debug logs and Sign out.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import '../platform/google_sign_in.dart';
import 'blocked_senders.dart';
import 'debug_log.dart';
import 'look.dart';
import 'sender_settings.dart';
import 'sign_in.dart';
import 'swipes.dart';
import 'widgets.dart';

/// How the person signs out, on this device or on the whole phone.
class SignOut {
  const SignOut(this.run, {this.countOtherWaitingChanges});

  final Future<void> Function() run;

  /// How many changes the other Kevin apps on the phone would lose. Null where
  /// no other app shares the login.
  final Future<int> Function()? countOtherWaitingChanges;
}

class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key, required this.api, this.onSettings, this.onlyNeedsYou, this.onSignOut});
  final MailApi api;

  /// The phone's notification choice. Null on the web, which shows none.
  final ValueNotifier<bool>? onlyNeedsYou;

  /// The app re-themes when this fires.
  final ValueChanged<Settings>? onSettings;

  /// Null in the demo, which has no login.
  final SignOut? onSignOut;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: SettingsView(
        api: api,
        onSettings: onSettings,
        onlyNeedsYou: onlyNeedsYou,
        onSignOut: onSignOut,
        onBack: () => Navigator.of(context).maybePop(),
      ),
    ),
  );
}

class SettingsView extends StatefulWidget {
  const SettingsView({
    super.key,
    required this.api,
    this.onSettings,
    this.onBack,
    this.onlyNeedsYou,
    this.onSignOut,
    this.hasShortcuts = false,
  });
  final MailApi api;

  /// This layout has keyboard shortcuts.
  final bool hasShortcuts;
  final ValueNotifier<bool>? onlyNeedsYou;
  final ValueChanged<Settings>? onSettings;
  final VoidCallback? onBack;
  final SignOut? onSignOut;

  @override
  State<SettingsView> createState() => _SettingsViewState();
}

class _SettingsViewState extends State<SettingsView> {
  Settings? _s;
  Me? _me;
  Connection? _conn;

  /// Null until it is known. An older server never says.
  KevinMemory? _memory;
  bool _failed = false, _connFailed = false, _signingOut = false;

  /// The server's client at Google, or null while nobody can log into Google here.
  String? _googleClientId;

  /// Null until it is known. An older server never says.
  bool? _sharesGoogleContacts;
  bool _isLoggingIntoGoogle = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (_failed) setState(() => _failed = false);
    final s = await guarded(context, () => widget.api.settings());
    if (!mounted) return;
    final me = await guarded(context, () => widget.api.me());
    if (!mounted) return;
    setState(() {
      _s = s ?? _s;
      _me = me ?? _me;
      _failed = _s == null || _me == null;
    });
    _loadMemory();
    _loadGoogleContacts();
    try {
      final c = await widget.api.connection();
      if (mounted) setState(() => _conn = c);
    } catch (_) {
      if (mounted) setState(() => _connFailed = true);
    }
  }

  /// Without an answer there is no switch, and the other settings still work.
  Future<void> _loadMemory() async {
    try {
      final memory = await widget.api.kevinMemory();
      if (mounted) setState(() => _memory = memory);
    } catch (_) {}
  }

  /// Without an answer there is no contacts row, and the other settings still work.
  Future<void> _loadGoogleContacts() async {
    if (!googleSignIn.isOffered) return;
    try {
      final clientId = await widget.api.googleClientId();
      if (clientId == null) return;
      final isShared = await widget.api.sharesGoogleContacts();
      if (!mounted) return;
      setState(() {
        _googleClientId = clientId;
        _sharesGoogleContacts = isShared;
      });
    } catch (_) {}
  }

  /// The same login as in [AddAccountScreen], for a person who has mail here already.
  Future<void> _logIntoGoogle() async {
    setState(() => _isLoggingIntoGoogle = true);
    final account = await _askGoogleForAccount();
    if (!mounted) return;
    setState(() => _isLoggingIntoGoogle = false);
    if (account != null) _load();
  }

  /// Null when the person said no, or when it failed and they were told why.
  Future<Account?> _askGoogleForAccount() async {
    final String? code;
    try {
      code = await googleSignIn.askForCode(_googleClientId!);
    } on GoogleSignInFailed {
      if (mounted) say(context, "Logging into Google didn't work on this phone. Try again.");
      return null;
    }
    if (code == null || !mounted) return null;
    return guarded(context, () => widget.api.addGoogleAccount(code!));
  }

  Future<void> _changeMemory(bool isOn) async {
    final memory = await guarded(context, () => widget.api.changeKevinMemory(isOn: isOn));
    if (memory != null && mounted) setState(() => _memory = memory);
  }

  Future<void> _save(Settings next) async {
    final before = _s;
    setState(() => _s = next);
    final saved = await guarded(context, () => widget.api.saveSettings(next));
    if (!mounted) return;
    if (saved == null) {
      setState(() => _s = before);
      return;
    }
    setState(() => _s = saved);
    widget.onSettings?.call(saved);
  }

  Settings _with({
    bool? backgroundReading,
    String? spamLevel,
    String? phishingLevel,
    bool? briefing,
    String? briefingTime,
    String? theme,
    bool? nudges,
    int? undoSendSeconds,
    Swipe? swipeLeft,
    Swipe? swipeRight,
    bool? keyboardShortcuts,
  }) {
    final s = _s!;
    return Settings(
      backgroundReading: backgroundReading ?? s.backgroundReading,
      spamLevel: spamLevel ?? s.spamLevel,
      phishingLevel: phishingLevel ?? s.phishingLevel,
      briefing: briefing ?? s.briefing,
      briefingTime: briefingTime ?? s.briefingTime,
      theme: theme ?? s.theme,
      nudges: nudges ?? s.nudges,
      undoSendSeconds: undoSendSeconds ?? s.undoSendSeconds,
      swipeLeft: swipeLeft ?? s.swipeLeft,
      swipeRight: swipeRight ?? s.swipeRight,
      keyboardShortcuts: keyboardShortcuts ?? s.keyboardShortcuts,
    );
  }

  Future<void> _pickTime() async {
    final parts = _s!.briefingTime.split(':');
    final picked = await showTimePicker(
      context: context,
      initialTime: TimeOfDay(hour: int.tryParse(parts.first) ?? 8, minute: int.tryParse(parts.last) ?? 0),
      helpText: 'Daily briefing time',
    );
    if (picked == null) return;
    String two(int n) => n.toString().padLeft(2, '0');
    _save(_with(briefing: true, briefingTime: '${two(picked.hour)}:${two(picked.minute)}'));
  }

  Future<void> _addAccount() async {
    final added = await Navigator.of(
      context,
    ).push<Account>(MaterialPageRoute(builder: (_) => AddAccountScreen(api: widget.api)));
    if (added != null) _load();
  }

  Future<void> _remove(Account a) async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Remove ${a.displayName}?'),
        content: const Text(
          "Kevin Email forgets this account and its copy of the mail. Your mail at the provider isn't touched.",
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep it')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Remove')),
        ],
      ),
    );
    if (sure != true || !mounted) return;
    await guarded(context, () => widget.api.removeAccount(a.id));
    _load();
  }

  /// Asks first. The screens go back to sign-in by themselves once it is done.
  Future<void> _signOut() async {
    final warning = await _otherAppsWarning();
    if (!mounted) return;
    final sure = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Sign out?'),
        content: Text(
          "This device forgets your login and its copy of your mail. Nothing at home or at your mail provider is "
          "deleted.$warning",
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Stay signed in')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Sign out')),
        ],
      ),
    );
    if (sure != true || !mounted) return;
    setState(() => _signingOut = true);
    await guarded(context, () => widget.onSignOut!.run());
    if (mounted) setState(() => _signingOut = false);
  }

  /// What signing out does to the other Kevin apps, to add to the question.
  Future<String> _otherAppsWarning() async {
    final countOtherWaitingChanges = widget.onSignOut!.countOtherWaitingChanges;
    if (countOtherWaitingChanges == null) return '';
    const warning = '\n\nThis also signs out the other Kevin apps on this phone.';
    final waitingCount = await countOtherWaitingChanges();
    if (waitingCount == 0) return warning;
    final changes = waitingCount == 1 ? 'A change' : '$waitingCount changes';
    return '$warning $changes in them not sent home yet will be lost.';
  }

  void _openBlockedSenders() {
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => BlockedSendersScreen(api: widget.api)));
  }

  void _openDebugLog() {
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => DebugLogScreen(api: widget.api)));
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final s = _s;
    return Column(
      children: [
        SizedBox(
          height: 56,
          child: Row(
            children: [
              if (widget.onBack != null) BackButton(onPressed: widget.onBack) else const SizedBox(width: 16),
              Semantics(
                header: true,
                child: Text(
                  'Settings',
                  style: TextStyle(fontSize: 21, fontWeight: FontWeight.w800, color: p.ink),
                ),
              ),
            ],
          ),
        ),
        Expanded(
          child: s == null || _me == null
              ? _waiting()
              : ListView(
                  padding: const EdgeInsets.only(bottom: 24),
                  children: [
                    const SectionTitle('Mail accounts'),
                    _group([
                      for (final a in _me?.accounts ?? const <Account>[]) _accountRow(a),
                      _row(
                        leading: CircleAvatar(
                          radius: 18,
                          backgroundColor: p.chip,
                          child: Icon(Icons.add, color: p.chipInk),
                        ),
                        title: 'Add Gmail or another IMAP account',
                        titleColor: p.accent,
                        onTap: _addAccount,
                      ),
                      _row(
                        leading: CircleAvatar(
                          radius: 18,
                          backgroundColor: p.edge,
                          child: Text(
                            'P',
                            style: TextStyle(color: p.soft, fontWeight: FontWeight.w800),
                          ),
                        ),
                        title: 'Proton Mail',
                        titleColor: p.soft,
                        trailing: const Pill('Coming later', kind: PillKind.plain),
                      ),
                    ]),
                    if (_sharesGoogleContacts != null) ...[
                      const SectionTitle('Contacts'),
                      _group([_googleContactsRow(isShared: _sharesGoogleContacts!)]),
                    ],
                    const SectionTitle('Kevin'),
                    _group([
                      _switch(
                        'Read new mail in the background',
                        'Sorts For you and finds to-dos.',
                        s.backgroundReading,
                        (v) => _save(_with(backgroundReading: v)),
                      ),
                      if (_memory?.isAvailable ?? false)
                        _switch(
                          "Kevin's memory",
                          s.backgroundReading
                              ? 'Remembers what matters in new mail and reminds you in the Kevin app.'
                              : 'Needs "Read new mail in the background" to be on.',
                          _memory!.isOn,
                          _changeMemory,
                        ),
                      _levelRow(
                        title: 'Spam filter',
                        help: spamLevelHelp(s.spamLevel),
                        level: s.spamLevel,
                        onChanged: (level) => _save(_with(spamLevel: level)),
                      ),
                      _levelRow(
                        title: 'Phishing detection',
                        help: phishingLevelHelp(s.phishingLevel),
                        level: s.phishingLevel,
                        onChanged: (level) => _save(_with(phishingLevel: level)),
                      ),
                      if (widget.onlyNeedsYou != null) _notifyRow(widget.onlyNeedsYou!),
                      _row(
                        title: 'Daily briefing',
                        subtitle: 'A short summary at the top of For you.',
                        trailing: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            SoftButton(label: s.briefing ? briefingClock(s.briefingTime) : 'Off', onPressed: _pickTime),
                            Switch(
                              value: s.briefing,
                              onChanged: (v) => _save(_with(briefing: v)),
                            ),
                          ],
                        ),
                      ),
                      if (s.nudges != null)
                        _row(
                          title: 'Nudges',
                          subtitle: 'Points out mail you sent that got no answer after 4 days.',
                          trailing: Switch(
                            value: s.nudges! && s.backgroundReading,
                            onChanged: s.backgroundReading ? (v) => _save(_with(nudges: v)) : null,
                          ),
                        ),
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 6, 16, 14),
                        child: Row(
                          children: [
                            const KevinOctopus(size: 24),
                            const SizedBox(width: 10),
                            Expanded(
                              child: Text(
                                'Kevin runs on your home server only. Your mail is never sent to a cloud AI.',
                                style: TextStyle(fontSize: 13, color: p.soft, fontWeight: FontWeight.w600),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ]),
                    const SectionTitle('Unwanted mail'),
                    _group([
                      _row(
                        title: 'Blocked senders',
                        subtitle: 'Their new mail goes to Kevin/Spam.',
                        trailing: Icon(Icons.chevron_right, color: p.soft),
                        onTap: _openBlockedSenders,
                      ),
                    ]),
                    if (s.undoSendSeconds != null) ...[
                      const SectionTitle('Sending'),
                      _group([
                        _undoSendRow(s.undoSendSeconds!),
                        for (final account in _me!.accounts)
                          if (account.signature != null) _senderRow(account),
                      ]),
                    ],
                    if (s.swipeLeft != null && s.swipeRight != null) ...[
                      const SectionTitle('Mail swipe actions'),
                      _group([
                        _swipeRow('Right swipe', s.swipeRight!, (choice) => _save(_with(swipeRight: choice))),
                        _swipeRow('Left swipe', s.swipeLeft!, (choice) => _save(_with(swipeLeft: choice))),
                      ]),
                    ],
                    if (widget.hasShortcuts && s.keyboardShortcuts != null) ...[
                      const SectionTitle('Keyboard'),
                      _group([
                        _switch(
                          'Keyboard shortcuts',
                          "The same keys as in Gmail. Press ? to see them.",
                          s.keyboardShortcuts!,
                          (isOn) => _save(_with(keyboardShortcuts: isOn)),
                        ),
                      ]),
                    ],
                    const SectionTitle('Security and app'),
                    _group([
                      _connectionRow(),
                      _row(
                        title: 'Theme',
                        trailing: SegmentedButton<String>(
                          showSelectedIcon: false,
                          segments: const [
                            ButtonSegment(value: 'system', label: Text('System')),
                            ButtonSegment(value: 'light', label: Text('Light')),
                            ButtonSegment(value: 'dark', label: Text('Dark')),
                          ],
                          selected: {s.theme},
                          onSelectionChanged: (v) => _save(_with(theme: v.first)),
                        ),
                      ),
                      _row(
                        title: 'Send debug logs',
                        subtitle: 'Kevin looks for what went wrong. No mail is sent.',
                        trailing: Icon(Icons.chevron_right, color: p.soft),
                        onTap: _openDebugLog,
                      ),
                    ]),
                    if (widget.onSignOut != null) _group([_signOutRow()]),
                  ],
                ),
        ),
      ],
    );
  }

  /// Sign out is here too: it must work when home can't be reached. At the
  /// top, because the message about home covers the bottom.
  Widget _waiting() => Column(
    children: [
      if (_failed && widget.onSignOut != null) _group([_signOutRow()]),
      Expanded(child: WaitingForHome(failed: _failed, onRetry: _load)),
    ],
  );

  Widget _signOutRow() => _row(
    title: _signingOut ? 'Signing out…' : 'Sign out',
    titleColor: context.mail.danger,
    onTap: _signingOut ? null : _signOut,
  );

  Widget _group(List<Widget> rows) => MailCard(
    padding: EdgeInsets.zero,
    margin: const EdgeInsets.fromLTRB(12, 4, 12, 8),
    child: Column(
      children: [
        for (final (i, r) in rows.indexed) ...[
          if (i > 0) Divider(height: 1, color: context.mail.edge, indent: 16, endIndent: 16),
          r,
        ],
      ],
    ),
  );

  Widget _row({
    Widget? leading,
    required String title,
    String? subtitle,
    Widget? trailing,
    VoidCallback? onTap,
    Color? titleColor,
  }) {
    final p = context.mail;
    return InkWell(
      onTap: onTap,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 56),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
          child: Row(
            children: [
              if (leading != null) ...[leading, const SizedBox(width: 12)],
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: titleColor ?? p.ink),
                    ),
                    if (subtitle != null) Text(subtitle, style: TextStyle(fontSize: 12.5, color: p.soft)),
                  ],
                ),
              ),
              ?trailing,
            ],
          ),
        ),
      ),
    );
  }

  Widget _switch(String title, String subtitle, bool value, ValueChanged<bool> onChanged) => MergeSemantics(
    child: _row(
      title: title,
      subtitle: subtitle,
      trailing: Switch(value: value, onChanged: onChanged),
      onTap: () => onChanged(!value),
    ),
  );

  /// Four levels don't fit beside the title on a phone, so the picker sits under it.
  Widget _levelRow({
    required String title,
    required String help,
    required String level,
    required ValueChanged<String> onChanged,
  }) {
    final p = context.mail;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: p.ink)),
          Text(help, style: TextStyle(fontSize: 12.5, color: p.soft)),
          const SizedBox(height: 8),
          SizedBox(
            width: double.infinity,
            child: SegmentedButton<String>(
              showSelectedIcon: false,
              segments: const [
                ButtonSegment(value: 'off', label: Text('Off')),
                ButtonSegment(value: 'relaxed', label: Text('Relaxed')),
                ButtonSegment(value: 'normal', label: Text('Normal')),
                ButtonSegment(value: 'strict', label: Text('Strict')),
              ],
              selected: {level},
              onSelectionChanged: (v) => onChanged(v.first),
            ),
          ),
        ],
      ),
    );
  }

  Widget _undoSendRow(int seconds) => _row(
    title: 'Undo send',
    subtitle: 'For how long you can take back an email you sent.',
    trailing: DropdownButton<int>(
      value: seconds,
      underline: const SizedBox.shrink(),
      items: [
        for (final choice in undoSendChoices) DropdownMenuItem(value: choice, child: Text('$choice seconds')),
      ],
      onChanged: (choice) => _save(_with(undoSendSeconds: choice)),
    ),
  );

  Widget _senderRow(Account account) => _row(
    title: 'Name and signature',
    subtitle: [account.senderName ?? '', account.email].where((part) => part.isNotEmpty).join(', '),
    trailing: Icon(Icons.chevron_right, color: context.mail.soft),
    onTap: () => _editSender(account),
  );

  Future<void> _editSender(Account account) async {
    final saved = await Navigator.of(
      context,
    ).push<Account>(MaterialPageRoute(builder: (_) => SenderScreen(api: widget.api, account: account)));
    if (saved != null && mounted) _load();
  }

  Widget _swipeRow(String title, Swipe chosen, ValueChanged<Swipe> onChanged) => _row(
    title: title,
    trailing: DropdownButton<Swipe>(
      value: chosen,
      underline: const SizedBox.shrink(),
      items: [
        for (final swipe in Swipe.values) DropdownMenuItem(value: swipe, child: Text(swipeName(swipe))),
      ],
      onChanged: (choice) => onChanged(choice!),
    ),
  );

  /// Kept on this phone, not at home: each phone can ring differently.
  Widget _notifyRow(ValueNotifier<bool> onlyNeedsYou) => ValueListenableBuilder<bool>(
    valueListenable: onlyNeedsYou,
    builder: (context, only, _) => _switch(
      'Only notify for mail that needs me',
      'Waits for Kevin to sort it. Off: all new Inbox mail rings.',
      only,
      (v) => onlyNeedsYou.value = v,
    ),
  );

  Widget _googleContactsRow({required bool isShared}) {
    if (isShared) {
      return _row(
        title: 'Google contacts',
        subtitle: 'Suggested when you fill in To.',
        trailing: const Pill('Connected', kind: PillKind.good),
      );
    }
    return _row(
      title: 'Google contacts',
      subtitle: 'Allow contacts at Google, and they are suggested when you fill in To. '
          'The same login covers your Gmail.',
      trailing: SoftButton(
        label: 'Log into Google',
        onPressed: _isLoggingIntoGoogle ? null : _logIntoGoogle,
      ),
    );
  }

  Widget _accountRow(Account a) {
    final p = context.mail;
    final ago = a.lastSync == null ? '' : ' Synced ${_ago(a.lastSync!)}.';
    final (status, kind) = switch (a.status) {
      AccountStatus.connected => ('Connected', PillKind.good),
      AccountStatus.syncing => ('Syncing', PillKind.kevin),
      AccountStatus.loginFailed => ('Log in again', PillKind.danger),
      AccountStatus.offline => ('Offline', PillKind.danger),
    };
    return _row(
      leading: Avatar(Address(email: a.email, name: a.displayName), size: 36),
      title: a.displayName,
      subtitle: '${a.kind == ProviderKind.protonBridge ? 'Proton Bridge' : 'IMAP'}, app password.$ago',
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Pill(status, kind: kind),
          PopupMenuButton<String>(
            tooltip: 'More for ${a.displayName}',
            icon: Icon(Icons.more_vert, color: p.soft),
            onSelected: (_) => _remove(a),
            itemBuilder: (_) => const [PopupMenuItem(value: 'remove', child: Text('Remove account'))],
          ),
        ],
      ),
    );
  }

  String _ago(DateTime t) {
    final d = mailNow().difference(t);
    if (d.inMinutes < 1) return 'just now';
    if (d.inMinutes < 60) return '${d.inMinutes} min ago';
    if (d.inHours < 24) return '${d.inHours} h ago';
    return shortDate(t);
  }

  Widget _connectionRow() {
    final c = _conn;
    final via = c?.via == 'vpn' ? 'Over VPN' : 'At home';
    final (subtitle, pill, kind) = c == null
        ? (
            _connFailed ? "Can't reach home right now." : 'Checking…',
            _connFailed ? 'Offline' : '…',
            _connFailed ? PillKind.danger : PillKind.plain,
          )
        : c.postQuantum
        ? ('$via. Post-quantum encryption is on.', 'Secure', PillKind.good)
        : ('$via. Encrypted, but not post-quantum (${c.tlsGroup}).', 'Classic', PillKind.danger);
    return Semantics(
      label: 'Connection to home. $subtitle',
      child: _row(
        title: 'Connection to home',
        subtitle: subtitle,
        trailing: Pill(pill, kind: kind),
      ),
    );
  }
}

/// What each spam level does, shown under the picker.
String spamLevelHelp(String level) {
  switch (level) {
    case 'off':
      return 'Spam stays in your Inbox.';
    case 'relaxed':
      return 'Only obvious junk from new senders goes to Kevin/Spam.';
    case 'strict':
      return 'Also moves marketing and cold sales pitches. Check Kevin/Spam now and then.';
    default:
      return 'Moves unwanted selling and junk to Kevin/Spam. Never deletes.';
  }
}

/// What each phishing level does, shown under the picker.
String phishingLevelHelp(String level) {
  switch (level) {
    case 'off':
      return 'No phishing warnings on new mail, and its links work. Check who wrote before you tap.';
    case 'relaxed':
      return 'Only warns about clear fakes.';
    case 'strict':
      return 'Also warns when Kevin is unsure. Some real mail will be flagged.';
    default:
      return 'Warns about mail that is after your money or passwords, and turns its links off.';
  }
}
