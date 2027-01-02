// Kevin/Spam: what Kevin moved out of the inbox, with Not spam, Delete and
// Undo. Nothing here is deleted unless the person taps Delete.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'look.dart';
import 'search.dart';
import 'thread.dart';
import 'widgets.dart';

class SpamScreen extends StatelessWidget {
  const SpamScreen({super.key, required this.api});
  final MailApi api;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: SpamView(
        api: api,
        onBack: () => Navigator.of(context).maybePop(),
        onSearch: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => SearchScreen(api: api))),
        onOpen: (t) => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => ThreadScreen(api: api, threadId: t.id, summary: t),
          ),
        ),
      ),
    ),
  );
}

class SpamView extends StatefulWidget {
  const SpamView({super.key, required this.api, required this.onOpen, this.onBack, this.onSearch, this.selectedId});
  final MailApi api;
  final ValueChanged<ThreadSummary> onOpen;
  final VoidCallback? onBack, onSearch;
  final String? selectedId;

  @override
  State<SpamView> createState() => _SpamViewState();
}

class _SpamViewState extends State<SpamView> {
  String? _nextCursor;
  List<ThreadSummary>? _threads;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    _firstLoad();
  }

  /// Loads the list when there is none yet, and remembers if that failed.
  Future<void> _firstLoad() async {
    if (_failed) setState(() => _failed = false);
    await _load();
    if (mounted && _threads == null) setState(() => _failed = true);
  }

  Future<ThreadPage> _readPage(String? cursor) => widget.api.threads(MailView.kevinSpam, cursor: cursor);

  /// Reads the list again, as far as it was read before.
  Future<void> _load() async {
    final length = _threads?.length ?? 0;
    final page = await guarded(context, () => readAsFarAs(length, _readPage));
    if (!mounted || page == null) return;
    setState(() {
      _threads = page.threads;
      _nextCursor = page.nextCursor;
    });
  }

  Future<bool> _loadMore() async {
    final cursor = _nextCursor;
    final page = await guarded(context, () => _readPage(cursor));
    if (page == null) return false;
    if (!mounted || cursor != _nextCursor) return true;
    setState(() {
      _threads = withNextPage(_threads ?? const [], page.threads);
      _nextCursor = page.nextCursor;
    });
    return true;
  }

  Future<void> _notSpam(ThreadSummary t) async {
    final thread = await guarded(context, () => widget.api.thread(t.id));
    if (thread == null || !mounted) return;
    final messageId = thread.messages.last.id;
    final ok = await guarded(context, () => widget.api.verdict(messageId, 'not_spam'));
    if (ok == null || !mounted) return;
    await _load();
    if (!mounted) return;
    final who = t.participants.firstOrNull?.shown ?? 'this sender';
    say(
      context,
      'Moved "${clip(t.subject, 40)}" back to your inbox. Kevin will trust $who from now on.',
      action: 'Undo',
      onAction: safeUndo(
        context,
        () => widget.api.verdict(messageId, 'spam'),
        then: () {
          if (mounted) _load();
        },
      ),
    );
  }

  Future<void> _delete(ThreadSummary t) async {
    final ok = await guarded(context, () => widget.api.act(t.id, 'trash'));
    if (ok == null || !mounted) return;
    await _load();
    if (!mounted) return;
    say(
      context,
      'Deleted "${clip(t.subject, 40)}"',
      action: 'Undo',
      onAction: safeUndo(
        context,
        () => widget.api.act(t.id, 'move', label: 'Kevin/Spam'),
        then: () {
          if (mounted) _load();
        },
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final threads = _threads;
    return Column(
      children: [
        SizedBox(
          height: 56,
          child: Row(
            children: [
              if (widget.onBack != null) BackButton(onPressed: widget.onBack) else const SizedBox(width: 16),
              Expanded(
                child: Semantics(
                  header: true,
                  child: Text(
                    'Kevin/Spam',
                    style: TextStyle(fontSize: 21, fontWeight: FontWeight.w800, color: p.ink),
                  ),
                ),
              ),
              if (widget.onSearch != null)
                IconButton(tooltip: 'Search', icon: const Icon(Icons.search), onPressed: widget.onSearch),
            ],
          ),
        ),
        Container(
          margin: const EdgeInsets.fromLTRB(12, 0, 12, 8),
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(color: p.warnTint, borderRadius: BorderRadius.circular(18)),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(Icons.info_outline, color: p.warnInk),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  'Kevin moved these out of your inbox. Nothing here is ever deleted, and it is a normal label in Gmail too.',
                  style: TextStyle(fontSize: 14, height: 1.4, fontWeight: FontWeight.w600, color: p.warnInk),
                ),
              ),
            ],
          ),
        ),
        Expanded(
          child: threads == null
              ? WaitingForHome(failed: _failed, onRetry: _firstLoad)
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    children: [
                      if (threads.isEmpty)
                        Padding(
                          padding: const EdgeInsets.all(40),
                          child: Center(
                            child: Text(
                              'Nothing in Kevin/Spam.',
                              style: TextStyle(color: p.soft, fontWeight: FontWeight.w700),
                            ),
                          ),
                        ),
                      for (final t in threads) _row(t),
                      if (_nextCursor != null)
                        LoadMoreRow(key: ValueKey('more-$_nextCursor'), load: _loadMore)
                      else if (threads.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.all(16),
                          child: Text(
                            "${threads.length == 1 ? '1 message' : '${threads.length} messages'}. Gmail's own spam folder is separate.",
                            textAlign: TextAlign.center,
                            style: TextStyle(fontSize: 12, color: p.soft),
                          ),
                        ),
                    ],
                  ),
                ),
        ),
      ],
    );
  }

  Widget _row(ThreadSummary t) {
    final p = context.mail;
    final phishing = t.kevin.verdict == Verdict.phishing;
    final who = t.participants.firstOrNull ?? const Address(email: '?');
    return Material(
      color: t.id == widget.selectedId ? p.tint : Colors.transparent,
      child: InkWell(
        onTap: () => widget.onOpen(t),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 10, 16, 10),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Avatar(who, phishing: phishing),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            who.shown,
                            style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: p.ink),
                          ),
                        ),
                        Text(shortDate(t.lastDate), style: TextStyle(fontSize: 12, color: p.soft)),
                      ],
                    ),
                    Text(
                      t.subject,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 14, color: p.ink),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      phishing
                          ? 'Phishing. ${t.kevin.reason.isEmpty ? 'Links are off.' : t.kevin.reason}'
                          : 'Kevin: ${t.kevin.reason.isEmpty ? 'looks like spam.' : _lowerFirst(t.kevin.reason)}',
                      style: TextStyle(
                        fontSize: 13,
                        fontStyle: FontStyle.italic,
                        color: phishing ? p.dangerInk : p.soft,
                      ),
                    ),
                    if (!phishing)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Wrap(
                          spacing: 8,
                          children: [
                            SoftButton(label: 'Not spam', onPressed: () => _notSpam(t)),
                            OutlinedButton(
                              onPressed: () => _delete(t),
                              style: OutlinedButton.styleFrom(
                                foregroundColor: p.dangerInk,
                                side: BorderSide(color: p.dangerEdge),
                                minimumSize: const Size(44, 44),
                                shape: const StadiumBorder(),
                              ),
                              child: const Text('Delete', style: TextStyle(fontWeight: FontWeight.w700)),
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
      ),
    );
  }

  static String _lowerFirst(String s) => s.isEmpty ? s : s[0].toLowerCase() + s.substring(1);
}
