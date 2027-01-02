// The three-pane layout for wide screens (the web app on a computer):
// mailboxes on the left, the list in the middle, the thread on the right.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'compose.dart';
import 'inbox.dart';
import 'look.dart';
import 'search.dart';
import 'settings.dart';
import 'spam.dart';
import 'thread.dart';
import 'widgets.dart';

enum _Right { empty, thread, compose, settings }

class WebLayout extends StatefulWidget {
  const WebLayout({super.key, required this.api, this.onSettings, this.onlyNeedsYou, this.onSignOut});
  final MailApi api;
  final ValueChanged<Settings>? onSettings;

  /// Null on the web; set on an Android tablet.
  final ValueNotifier<bool>? onlyNeedsYou;
  final SignOut? onSignOut;

  @override
  State<WebLayout> createState() => _WebLayoutState();
}

class _WebLayoutState extends State<WebLayout> {
  MailView _view = MailView.forYou;
  bool _searching = false;
  _Right _right = _Right.empty;
  ThreadSummary? _summary;
  String? _threadId;
  bool _inTrash = false;
  ComposeSeed _seed = const ComposeSeed();
  Me? _me;
  Connection? _conn;
  final _list = GlobalKey<InboxListState>();

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final me = await widget.api.me();
      final c = await widget.api.connection();
      if (mounted) {
        setState(() {
          _me = me;
          _conn = c;
        });
      }
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {}
  }

  // A fresh key per open thread or draft, so the right pane's draft can be
  // saved before the pane changes.
  var _threadKey = GlobalKey<ThreadViewState>();
  var _composeKey = GlobalKey<ComposeEditorState>();

  /// Saves whatever is being written in the right pane, then changes it.
  /// The pane stays when saving failed and the person keeps writing.
  Future<void> _leave(VoidCallback change) async {
    if (await _composeKey.currentState?.saveIfDirty() == false) return;
    if (await _threadKey.currentState?.saveDraft() == false) return;
    if (mounted) setState(change);
  }

  void _compose(ComposeSeed seed) => _leave(() {
    _composeKey = GlobalKey<ComposeEditorState>();
    _seed = seed;
    _right = _Right.compose;
  });

  /// A draft opens for writing, any other mail for reading.
  Future<void> _openFromList(ThreadSummary t) async {
    if (_view == MailView.drafts) {
      final thread = await guarded(context, () => widget.api.thread(t.id));
      if (thread == null || !mounted) return;
      final seed = ComposeSeed.draft(thread);
      if (seed != null) {
        _compose(seed);
        return;
      }
    }
    _open(t.id, t, _view == MailView.trash);
  }

  void _open(String threadId, [ThreadSummary? s, bool inTrash = false]) => _leave(() {
    _inTrash = inTrash;
    _threadKey = GlobalKey<ThreadViewState>();
    _threadId = threadId;
    _summary = s;
    _right = _Right.thread;
  });

  /// Goes through [_leave] so an inline reply is saved before the thread closes.
  void _closeThread() {
    _leave(() {
      _right = _Right.empty;
      _threadId = null;
    });
    _list.currentState?.reload();
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Scaffold(
      body: SafeArea(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            SizedBox(width: 232, child: _nav()),
            VerticalDivider(width: 1, color: p.edge),
            SizedBox(width: 380, child: _middle()),
            VerticalDivider(width: 1, color: p.edge),
            Expanded(child: _main()),
          ],
        ),
      ),
    );
  }

  Widget _nav() {
    final p = context.mail;
    final account = _me?.accounts.firstOrNull;
    final conn = _conn;
    Widget item(String label, bool selected, VoidCallback onTap, {IconData? icon}) => Padding(
      padding: const EdgeInsets.only(bottom: 2),
      child: Semantics(
        selected: selected,
        child: Material(
          color: selected ? p.tint : Colors.transparent,
          borderRadius: BorderRadius.circular(99),
          child: InkWell(
            borderRadius: BorderRadius.circular(99),
            onTap: onTap,
            child: Container(
              height: 44,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              alignment: Alignment.centerLeft,
              child: Row(
                children: [
                  if (icon != null) ...[
                    Icon(icon, size: 20, color: selected ? p.chipInk : p.soft),
                    const SizedBox(width: 10),
                  ],
                  Flexible(
                    child: Text(
                      label,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontWeight: selected ? FontWeight.w800 : FontWeight.w700,
                        color: selected ? p.chipInk : p.ink,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
    return Semantics(
      container: true,
      label: 'Mailboxes',
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 16, 12, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 0, 8, 14),
              child: Row(
                children: [
                  const KevinOctopus(size: 34),
                  const SizedBox(width: 10),
                  Flexible(
                    child: Text(
                      'Kevin Email',
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: p.ink),
                    ),
                  ),
                ],
              ),
            ),
            Align(
              alignment: Alignment.centerLeft,
              child: Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: AccentButton(
                  label: 'Compose',
                  icon: Icons.edit_outlined,
                  height: 52,
                  onPressed: () => _compose(const ComposeSeed()),
                ),
              ),
            ),
            Expanded(
              child: ListView(
                children: [
                  for (final v in MailView.values)
                    item(
                      viewName(v),
                      _view == v && !_searching,
                      () => setState(() {
                        _view = v;
                        _searching = false;
                      }),
                    ),
                ],
              ),
            ),
            item(
              'Settings',
              _right == _Right.settings,
              () => _leave(() => _right = _Right.settings),
              icon: Icons.settings_outlined,
            ),
            Container(
              padding: const EdgeInsets.fromLTRB(8, 10, 8, 0),
              decoration: BoxDecoration(
                border: Border(top: BorderSide(color: p.edge)),
              ),
              child: Row(
                children: [
                  if (account != null) Avatar(Address(email: account.email, name: account.displayName), size: 32),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          account?.displayName ?? '',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13, color: p.ink),
                        ),
                        if (conn != null)
                          Text(
                            conn.postQuantum
                                ? 'Secure, ${conn.via == 'vpn' ? 'over VPN' : 'at home'}'
                                : 'Classic encryption',
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w700,
                              color: conn.postQuantum ? p.good : p.dangerInk,
                            ),
                          ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _middle() {
    final p = context.mail;
    if (_searching) {
      return SearchView(
        api: widget.api,
        selectedId: _threadId,
        onBack: () => setState(() => _searching = false),
        onOpen: _open,
      );
    }
    if (_view == MailView.kevinSpam) {
      return SpamView(api: widget.api, selectedId: _threadId, onOpen: (t) => _open(t.id, t));
    }
    return InboxList(
      key: _list,
      api: widget.api,
      view: _view,
      selectedId: _threadId,
      onOpen: _openFromList,
      onCompose: _compose,
      header: Padding(
        padding: const EdgeInsets.fromLTRB(12, 16, 12, 0),
        child: Semantics(
          button: true,
          child: InkWell(
            borderRadius: BorderRadius.circular(99),
            onTap: () => setState(() => _searching = true),
            child: Container(
              height: 48,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              decoration: BoxDecoration(
                color: p.card,
                border: Border.all(color: p.edge),
                borderRadius: BorderRadius.circular(99),
              ),
              child: Row(
                children: [
                  Icon(Icons.search, color: p.soft),
                  const SizedBox(width: 10),
                  Flexible(
                    child: Text(
                      'Search or ask your inbox',
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(color: p.soft, fontSize: 15),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _main() {
    final p = context.mail;
    switch (_right) {
      case _Right.thread:
        return ThreadView(
          key: _threadKey,
          api: widget.api,
          threadId: _threadId!,
          summary: _summary,
          inTrash: _inTrash,
          wide: true,
          onDone: _closeThread,
          onCompose: _compose,
        );
      case _Right.compose:
        return Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 760),
            child: ComposeEditor(
              key: _composeKey,
              api: widget.api,
              seed: _seed,
              onReopen: _compose,
              onClose: () => _leave(() => _right = _Right.empty),
              onSent: () {
                setState(() => _right = _Right.empty);
                _list.currentState?.reload();
              },
            ),
          ),
        );
      case _Right.settings:
        return Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: SettingsView(
              api: widget.api,
              onSettings: widget.onSettings,
              onlyNeedsYou: widget.onlyNeedsYou,
              onSignOut: widget.onSignOut,
            ),
          ),
        );
      case _Right.empty:
        return Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const KevinOctopus(size: 56),
              const SizedBox(height: 12),
              Text(
                'Pick a message to read it here.',
                style: TextStyle(color: p.soft, fontWeight: FontWeight.w700, fontSize: 15),
              ),
            ],
          ),
        );
    }
  }
}
