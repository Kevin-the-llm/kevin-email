// A thread: Kevin's summary card, the messages, Kevin's suggested replies,
// and the phishing warning when Kevin flags the mail. ThreadView is shared
// by the phone screen and the web layout's right pane.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'attachments.dart';
import 'bookings_card.dart';
import 'compose.dart';
import 'invitation_card.dart';
import 'labels.dart';
import 'later.dart';
import 'links.dart';
import 'look.dart';
import 'message_body.dart';
import 'report.dart';
import 'shortcuts.dart';
import 'thread_moves.dart' as moves;
import 'unwanted.dart';
import 'widgets.dart';

/// The phone screen around a ThreadView.
class ThreadScreen extends StatelessWidget {
  const ThreadScreen({super.key, required this.api, required this.threadId, this.summary, this.inTrash = false});
  final MailApi api;
  final String threadId;
  final ThreadSummary? summary;

  /// See [ThreadView.inTrash].
  final bool inTrash;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: ThreadView(
        api: api,
        threadId: threadId,
        summary: summary,
        inTrash: inTrash,
        onDone: () => Navigator.of(context).maybePop(),
        onCompose: (seed) => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => ComposeScreen(api: api, seed: seed),
          ),
        ),
      ),
    ),
  );
}

class ThreadView extends StatefulWidget {
  const ThreadView({
    super.key,
    required this.api,
    required this.threadId,
    required this.onDone,
    required this.onCompose,
    this.summary,
    this.onLabelsChanged,
    this.inTrash = false,
    this.wide = false,
  });

  final MailApi api;
  final String threadId;
  final ThreadSummary? summary;

  /// Shows what was deleted from the thread, to read or to take out of Trash.
  final bool inTrash;

  /// After the labels changed. There may be a new one.
  final VoidCallback? onLabelsChanged;

  /// After archive, delete or a move: close the thread.
  final VoidCallback onDone;

  /// Opens Compose. The web layout answers the last message inline instead.
  final ValueChanged<ComposeSeed> onCompose;
  final bool wide;

  @override
  State<ThreadView> createState() => ThreadViewState();
}

class ThreadViewState extends State<ThreadView> {
  Thread? _thread;
  bool _failed = false;
  KevinSummary? _sum;
  bool _sumLoading = false, _sumHidden = false, _sumBusy = false;
  List<String>? _replies;
  BookingList _bookings = const BookingList();
  bool _isMakingTask = false;

  /// The account's labels, or null when it can't have any.
  List<String>? _labels;
  bool _showEarlier = false;

  /// The inline reply (web) goes to everyone, not only the sender.
  bool _replyAll = false;

  /// The earlier messages that are open in full, by id.
  final _opened = <String>{};
  final _inlineKey = GlobalKey<ComposeEditorState>();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(ThreadView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.threadId != widget.threadId || oldWidget.inTrash != widget.inTrash) {
      setState(() {
        _thread = null;
        _failed = false;
        _sum = null;
        _replies = null;
        _bookings = const BookingList();
        _showEarlier = false;
        _replyAll = false;
        _sumHidden = false;
      });
      _load();
    }
  }

  Future<void> _load() async {
    final id = widget.threadId;
    if (_failed) setState(() => _failed = false);
    final t = await guarded(context, () => widget.api.thread(id, trash: widget.inTrash));
    if (!mounted || id != widget.threadId) return;
    if (t == null) {
      setState(() => _failed = true);
      return;
    }
    setState(() {
      _thread = t;
      _sum = t.summary;
    });
    _loadLabels(t.accountId);
    if (widget.inTrash) return;
    if (widget.summary?.unread ?? !t.messages.last.seen) {
      guarded(context, () => widget.api.act(id, 'read'));
    }
    if (_phishing(t)) return;
    final long = t.messages.length >= 3 || (widget.summary?.messageCount ?? 0) >= 3;
    if (_sum == null && long) _summarize();
    _loadReplies();
    _loadBookings();
  }

  Future<void> _loadLabels(String accountId) async {
    final labels = await readLabels(widget.api);
    if (mounted) setState(() => _labels = labels[accountId]);
  }

  Future<void> _changeLabels() async {
    final api = widget.api;
    final threadId = widget.threadId;
    final before = _thread!.labels;
    final changes = await askLabels(context, names: _labels!, labelsOfThreads: [before]);
    if (changes == null || !mounted) return;
    final done = await guarded(context, () async {
      await changeLabels(api, threadId, changes);
      return true;
    });
    if (!mounted) return;
    _showChangedLabels(threadId);
    if (done == null) return;
    say(
      context,
      'Labels changed',
      action: 'Undo',
      onAction: safeUndo(
        context,
        () => changeLabels(api, threadId, reverseOf(changes, before)),
        then: () {
          if (mounted) _showChangedLabels(threadId);
        },
      ),
    );
  }

  Future<void> _showChangedLabels(String threadId) async {
    widget.onLabelsChanged?.call();
    if (threadId != widget.threadId) return;
    final changed = await guarded(context, () => widget.api.thread(threadId));
    if (changed == null || !mounted || threadId != widget.threadId) return;
    setState(() => _thread = changed);
    _loadLabels(changed.accountId);
  }

  /// Any phishing message shows the warning, even with a harmless reply after it.
  bool _phishing(Thread t) => t.messages.any((m) => m.kevin.verdict == Verdict.phishing);

  Future<void> _summarize() async {
    setState(() {
      _sumLoading = true;
      _sumBusy = false;
      _sumHidden = false;
    });
    try {
      final s = await widget.api.summarize(widget.threadId);
      if (mounted) setState(() => _sum = s);
    } on KevinBusy {
      if (mounted) setState(() => _sumBusy = true);
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {
      // Home unreachable or Kevin not built yet: show the same "try later" card.
      if (mounted) setState(() => _sumBusy = true);
    } finally {
      if (mounted) setState(() => _sumLoading = false);
    }
  }

  /// The card is an extra: when the bookings don't come, the thread says nothing.
  Future<void> _loadBookings() async {
    final id = widget.threadId;
    try {
      final found = await widget.api.bookings(id);
      if (mounted && id == widget.threadId) setState(() => _bookings = found);
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {
      return;
    }
  }

  Future<void> _loadReplies() async {
    try {
      final r = await widget.api.suggestReplies(widget.threadId);
      if (mounted) setState(() => _replies = r);
    } on KevinBusy {
      if (mounted) setState(() => _replies = const []);
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {
      if (mounted) setState(() => _replies = const []);
    }
  }

  /// Saves the inline reply (web) before this thread is left. Returns false
  /// when it could not be saved and the person wants to keep writing.
  Future<bool> saveDraft() async => await _inlineKey.currentState?.saveIfDirty() ?? true;

  /// Does [action], says so, and closes the thread.
  Future<void> _act(String action, String done, {String? label, DateTime? until, Future<void> Function()? undo}) async {
    final r = await guarded(context, () => widget.api.act(widget.threadId, action, label: label, until: until));
    if (r == null || !mounted) return;
    _sayAndClose(done, undo);
  }

  void _sayAndClose(String done, Future<void> Function()? undo) {
    say(context, done, action: undo == null ? null : 'Undo', onAction: undo == null ? null : safeUndo(context, undo));
    widget.onDone();
  }

  /// An Undo that puts this thread back where it is now.
  Future<void> Function() _backToHere() {
    final api = widget.api;
    final threadId = widget.threadId;
    final thread = _thread!;
    return () => moves.putBack(api, threadId, thread.labels, snoozedUntil: thread.snoozedUntil);
  }

  /// The keys that work on the open thread. They do what its buttons do.
  KeyActions get keys {
    final t = _thread;
    if (t == null || widget.inTrash) return const {};
    final canReport = moves.newestReceived(t) != null && !moves.hasAnyLabel(t.labels, const {'kevin/spam'});
    return {
      if (!_isArchived(t)) 'e': _archive,
      '#': _delete,
      'U': _markUnread,
      if (canReport) '!': () => _report('spam', 'Reported as spam'),
      // The warning about phishing has no other buttons.
      if (!_phishing(t)) ...{
        's': _star,
        if (_canMute(t)) 'm': t.muted! ? _unmute : _mute,
        if (_canSnooze(t)) 'b': _snooze,
        if (_labels != null) 'l': _changeLabels,
        if (_canMove(t)) 'v': _moveToLabel,
        if (t.canMakeTask) 'T': _makeTask,
        'r': () => _answerByKey(t.messages.last, AnswerKind.reply),
        'a': () => _answerByKey(t.messages.last, AnswerKind.replyAll),
        'f': () => _answerByKey(t.messages.last, AnswerKind.forward),
      },
    };
  }

  void _answerByKey(Message message, AnswerKind kind) {
    _answer(message, kind);
    if (kind != AnswerKind.forward) _inlineKey.currentState?.focusBody();
  }

  Future<void> _archive() => _act('archive', 'Archived', undo: _backToHere());

  Future<void> _markUnread() => _act('unread', 'Marked unread');

  Future<void> _star() async {
    final isStarred = _thread!.messages.last.starred;
    await guarded(context, () => widget.api.act(widget.threadId, isStarred ? 'unstar' : 'star'));
    _load();
  }

  Future<void> _delete() => _act('trash', 'Deleted', undo: _backToHere());

  Future<void> _snooze() async {
    final until = await askSnooze(context);
    if (until == null || !mounted) return;
    await _act('snooze', 'Snoozed until ${laterTime(until)}', until: until, undo: _backToHere());
  }

  Future<void> _mute() {
    final api = widget.api;
    final threadId = widget.threadId;
    final thread = _thread!;
    return _act(
      'mute',
      'Muted',
      undo: () => moves.undoMute(api, threadId, thread.labels, snoozedUntil: thread.snoozedUntil),
    );
  }

  /// The thread stays open: unmuting does not move it.
  Future<void> _unmute() async {
    final done = await guarded(context, () => widget.api.act(widget.threadId, 'unmute'));
    if (done == null || !mounted) return;
    say(context, 'Unmuted');
    _load();
  }

  Future<void> _moveToLabel() async {
    final name = await askMove(context, _labels!);
    if (name == null || !mounted) return;
    final api = widget.api;
    final threadId = widget.threadId;
    final thread = _thread!;
    await _act(
      'move',
      'Moved to $name',
      label: name,
      undo: () => moves.undoMove(api, threadId, name, thread.labels, snoozedUntil: thread.snoozedUntil),
    );
  }

  Future<void> _report(String verdict, String done) async {
    final api = widget.api;
    final threadId = widget.threadId;
    final thread = _thread!;
    final messageId = await guarded(context, () => moves.report(api, threadId, verdict));
    if (messageId == null || !mounted) return;
    _sayAndClose(done, () {
      return moves.takeBackReport(api, threadId, messageId, thread.labels, snoozedUntil: thread.snoozedUntil);
    });
  }

  Future<void> _notSpam() async {
    final api = widget.api;
    final message = moves.newestReceived(_thread!);
    if (message == null) return;
    final mark = await guarded(context, () => api.verdict(message.id, 'not_spam'));
    if (mark == null || !mounted) return;
    _sayAndClose('Moved to Inbox', () => api.verdict(message.id, 'spam'));
  }

  /// Makes a task that links back to this thread. One that is there already, like
  /// one that Kevin found himself, is only named, unless the person wants another.
  Future<void> _makeTask({bool again = false}) async {
    if (_isMakingTask) return;
    setState(() => _isMakingTask = true);
    final api = widget.api;
    final task = await guarded(context, () => api.makeTask(widget.threadId, again: again));
    if (!mounted) return;
    setState(() => _isMakingTask = false);
    if (task == null) return;
    if (task.isNew) {
      say(context, 'Added to Kevin Tasks', action: 'Undo', onAction: safeUndo(context, () => api.deleteTask(task.id)));
      return;
    }
    final threadId = widget.threadId;
    say(
      context,
      'Already in Kevin Tasks: ${task.title}',
      action: 'Add another',
      onAction: () {
        if (mounted && widget.threadId == threadId) _makeTask(again: true);
      },
    );
  }

  /// Opens Compose, or on the web uses the inline box when it is on screen
  /// and [message] is the one it answers.
  void _answer(Message message, AnswerKind kind) {
    final seed = ComposeSeed.answer(_thread!, message, kind);
    final inlineBox = _inlineKey.currentState;
    final isLast = message.id == _thread!.messages.last.id;
    if (kind == AnswerKind.forward || !isLast || inlineBox == null) {
      widget.onCompose(seed);
      return;
    }
    setState(() => _replyAll = kind == AnswerKind.replyAll);
    inlineBox.setRecipients(seed);
    Scrollable.ensureVisible(inlineBox.context, duration: const Duration(milliseconds: 200));
  }

  /// Starts a draft with one of Kevin's suggested replies.
  void _useSuggestion(String body) {
    final inlineBox = _inlineKey.currentState;
    if (inlineBox != null) {
      inlineBox.setBody(body);
      return;
    }
    widget.onCompose(ComposeSeed.answer(_thread!, _thread!.messages.last, _inlineKind, body: body));
  }

  AnswerKind get _inlineKind => _replyAll ? AnswerKind.replyAll : AnswerKind.reply;

  @override
  Widget build(BuildContext context) {
    final t = _thread;
    final p = context.mail;
    if (t == null) return _waiting();
    if (_phishing(t)) {
      return PhishingView(
        api: widget.api,
        thread: t,
        wide: widget.wide,
        onBack: widget.wide ? null : widget.onDone,
        onMoved: widget.onDone,
        onSafe: () {
          setState(() => _thread = null);
          _load();
        },
        onDelete: widget.inTrash ? null : _delete,
      );
    }

    final labels = ownLabels(t.labels, _labels ?? const []);
    final last = t.messages.last;
    final sender = moves.newestReceived(t);
    final earlier = t.messages.sublist(0, t.messages.length - 1);
    final children = <Widget>[
      Padding(
        padding: EdgeInsets.fromLTRB(widget.wide ? 0 : 16, 4, 16, 8),
        child: Semantics(
          header: true,
          child: Text(
            t.subject.isEmpty ? '(no subject)' : t.subject,
            style: TextStyle(fontSize: widget.wide ? 24 : 21, height: 1.25, fontWeight: FontWeight.w800, color: p.ink),
          ),
        ),
      ),
      if (t.snoozedUntil != null)
        Padding(padding: EdgeInsets.fromLTRB(widget.wide ? 0 : 16, 0, 16, 8), child: SnoozedNote(t.snoozedUntil!)),
      if (t.muted ?? false)
        Padding(padding: EdgeInsets.fromLTRB(widget.wide ? 0 : 16, 0, 16, 8), child: const MutedNote()),
      if (sender != null && sender.senderBlocked)
        Padding(
          padding: EdgeInsets.fromLTRB(widget.wide ? 0 : 16, 0, 16, 8),
          child: BlockedNote(sender: sender.from, onUnblock: () => _setBlocked(sender.from, isBlocked: false)),
        ),
      if (labels.isNotEmpty)
        Padding(padding: EdgeInsets.fromLTRB(widget.wide ? 0 : 16, 0, 16, 8), child: LabelChips(labels)),
      if (widget.inTrash) _trashNote() else _summaryCard(),
      if (_bookings.calendarAddress != null && _bookings.bookings.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(top: 12),
          child: BookingsCard(
            found: _bookings,
            subject: t.subject,
            margin: EdgeInsets.symmetric(horizontal: _pad),
          ),
        ),
      if (earlier.isNotEmpty && !_showEarlier)
        Padding(
          padding: EdgeInsets.fromLTRB(_pad, 12, _pad, 0),
          child: OutlinedButton(
            onPressed: () => setState(() => _showEarlier = true),
            style: OutlinedButton.styleFrom(
              minimumSize: const Size.fromHeight(44),
              backgroundColor: p.chip,
              foregroundColor: p.soft,
              side: BorderSide(color: p.edge),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
            ),
            child: Text(
              earlier.length == 1 ? '1 earlier message' : '${earlier.length} earlier messages',
              style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
            ),
          ),
        ),
      if (_showEarlier)
        for (final m in earlier)
          Padding(
            padding: EdgeInsets.fromLTRB(_pad, 8, _pad, 0),
            child: MessageCard(
              message: m,
              api: widget.api,
              collapsed: !_opened.contains(m.id),
              onAnswer: widget.inTrash ? null : (kind) => _answer(m, kind),
              onToggle: () => setState(() {
                if (!_opened.remove(m.id)) _opened.add(m.id);
              }),
            ),
          ),
      Padding(
        padding: EdgeInsets.fromLTRB(_pad, 8, _pad, 0),
        child: MessageCard(
          message: last,
          api: widget.api,
          onAnswer: widget.inTrash ? null : (kind) => _answer(last, kind),
        ),
      ),
      _suggested(),
      if (!widget.inTrash) _answerButtons(last),
      if (widget.wide && !widget.inTrash)
        Padding(
          padding: const EdgeInsets.only(top: 14),
          child: ComposeEditor(
            key: _inlineKey,
            api: widget.api,
            seed: ComposeSeed.answer(t, last, _inlineKind),
            onReopen: widget.onCompose,
            compact: true,
          ),
        ),
      const SizedBox(height: 16),
    ];

    return Column(
      children: [
        _bar(t),
        Expanded(
          child: widget.wide ? _wideScroll(children) : ListView(padding: EdgeInsets.zero, children: children),
        ),
        if (!widget.wide && !widget.inTrash) _bottomBar(last),
      ],
    );
  }

  /// A ListView drops what is far off screen, and with it the words typed in
  /// the inline box. This keeps the box while a long message is scrolled.
  Widget _wideScroll(List<Widget> children) => SingleChildScrollView(
    padding: const EdgeInsets.symmetric(horizontal: 24),
    child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: children),
  );

  /// Before the thread is here. The phone has a back button from the start.
  Widget _waiting() => Column(
    children: [
      if (!widget.wide)
        SizedBox(
          height: 52,
          child: Align(
            alignment: Alignment.centerLeft,
            child: BackButton(onPressed: widget.onDone),
          ),
        ),
      Expanded(
        child: WaitingForHome(failed: _failed, onRetry: _load),
      ),
    ],
  );

  double get _pad => widget.wide ? 0 : 12;

  Widget _trashNote() => Padding(
    padding: EdgeInsets.symmetric(horizontal: widget.wide ? 0 : 16),
    child: Text(
      'This is in Trash. Your mail provider deletes it for good after a while, Gmail after 30 days.',
      style: TextStyle(fontSize: 13, color: context.mail.soft),
    ),
  );

  /// The same rule as the server's Archived view: out of the inbox, with a
  /// message someone sent you that isn't spam or trash. Sent and Drafts stay out.
  bool _isArchived(Thread t) {
    if (moves.hasAnyLabel(t.labels, const {'inbox'})) return false;
    const ownOrDead = {'sent', 'drafts', 'draft', 'trash', 'spam', 'kevin/spam'};
    for (final message in t.messages) {
      if (!moves.hasAnyLabel(message.labels, ownOrDead)) return true;
    }
    return false;
  }

  /// Archive while the thread is in the inbox; once archived, offer the way back.
  Widget _archiveOrMoveToInbox(Thread t) {
    if (_isArchived(t)) {
      return IconButton(
        tooltip: 'Move to Inbox',
        icon: const Icon(Icons.move_to_inbox_outlined),
        onPressed: () => _act('move', 'Moved to Inbox', label: 'INBOX', undo: _backToHere()),
      );
    }
    return IconButton(
      tooltip: 'Archive',
      icon: const Icon(Icons.archive_outlined),
      onPressed: _archive,
    );
  }

  Widget _bar(Thread t) {
    final last = t.messages.last;
    final buttons = widget.inTrash ? [_restoreButton()] : _buttons(t, last);
    return SizedBox(
      height: 52,
      child: Row(
        children: [
          if (!widget.wide) BackButton(onPressed: widget.onDone) else const SizedBox(width: 16),
          // Smaller on a very narrow phone, where they don't all fit.
          Expanded(
            child: FittedBox(
              fit: BoxFit.scaleDown,
              alignment: Alignment.centerRight,
              child: Row(children: buttons),
            ),
          ),
          const SizedBox(width: 4),
        ],
      ),
    );
  }

  Widget _restoreButton() => IconButton(
    tooltip: 'Move to Inbox',
    icon: const Icon(Icons.move_to_inbox_outlined),
    onPressed: () => _act('restore', 'Moved to Inbox'),
  );

  List<Widget> _buttons(Thread t, Message last) => [
    _archiveOrMoveToInbox(t),
    IconButton(tooltip: 'Delete', icon: const Icon(Icons.delete_outline), onPressed: _delete),
    IconButton(
      tooltip: 'Mark unread',
      icon: const Icon(Icons.mark_email_unread_outlined),
      onPressed: _markUnread,
    ),
    IconButton(
      tooltip: last.starred ? 'Unstar' : 'Star',
      icon: Icon(last.starred ? Icons.star_rounded : Icons.star_outline_rounded),
      onPressed: _star,
    ),
    if (t.canMakeTask)
      IconButton(
        tooltip: 'Add to Kevin Tasks',
        icon: const Icon(Icons.add_task),
        onPressed: _isMakingTask ? null : _makeTask,
      ),
    KevinVerdictBadge(mark: last.kevin, onPressed: () => _askKevin()),
    if (_labels != null || moves.newestReceived(t) != null) _moreMenu(t),
  ];

  Widget _moreMenu(Thread t) => PopupMenuButton<VoidCallback>(
    tooltip: 'More',
    icon: const Icon(Icons.more_vert),
    onSelected: (chosen) => chosen(),
    itemBuilder: (_) => [
      if (_canSnooze(t))
        PopupMenuItem(value: _snooze, child: Text(t.snoozedUntil == null ? 'Snooze' : 'Change snooze time')),
      if (_labels != null) PopupMenuItem(value: _changeLabels, child: const Text('Labels')),
      if (_canMove(t)) PopupMenuItem(value: _moveToLabel, child: const Text('Move to')),
      if (_canMute(t))
        PopupMenuItem(value: t.muted! ? _unmute : _mute, child: Text(t.muted! ? 'Unmute' : 'Mute')),
      ..._reportItems(t),
      ?_blockItem(t),
    ],
  );

  /// Only Gmail accounts have labels to move to.
  bool _canMove(Thread t) => (_labels?.isNotEmpty ?? false) && _canSnooze(t);

  bool _canMute(Thread t) => t.muted != null && _canSnooze(t);

  /// Blocks who wrote the newest received message, or lets them in again.
  PopupMenuItem<VoidCallback>? _blockItem(Thread t) {
    final message = moves.newestReceived(t);
    if (message == null) return null;
    final sender = message.from;
    final isBlocked = message.senderBlocked;
    return PopupMenuItem(
      value: () => _setBlocked(sender, isBlocked: !isBlocked),
      child: Text(
        isBlocked ? 'Unblock ${sender.shown}' : 'Block ${sender.shown}',
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
      ),
    );
  }

  Future<void> _setBlocked(Address sender, {required bool isBlocked}) {
    final threadId = widget.threadId;
    void showChange() => _showAgain(threadId);
    if (isBlocked) return blockSender(context, widget.api, sender, onChanged: showChange);
    return unblockSender(context, widget.api, sender, onChanged: showChange);
  }

  /// Reads the thread again, unless another one is open by now.
  Future<void> _showAgain(String threadId) async {
    if (!mounted || threadId != widget.threadId) return;
    final changed = await guarded(context, () => widget.api.thread(threadId, trash: widget.inTrash));
    if (changed == null || !mounted || threadId != widget.threadId) return;
    setState(() => _thread = changed);
  }

  bool _canSnooze(Thread t) => moves.newestReceived(t) != null && !moves.hasAnyLabel(t.labels, const {'kevin/spam'});

  List<PopupMenuItem<VoidCallback>> _reportItems(Thread t) {
    if (moves.newestReceived(t) == null) return const [];
    if (moves.hasAnyLabel(t.labels, const {'kevin/spam'})) {
      return [PopupMenuItem(value: _notSpam, child: const Text('Not spam'))];
    }
    return [
      PopupMenuItem(value: () => _report('spam', 'Reported as spam'), child: const Text('Report spam')),
      PopupMenuItem(value: () => _report('phishing', 'Reported as phishing'), child: const Text('Report phishing')),
    ];
  }

  void _askKevin() => say(context, 'Asking Kevin about one thread is coming later.');

  Widget _summaryCard() {
    final p = context.mail;
    final s = _sum;
    final margin = EdgeInsets.symmetric(horizontal: _pad);
    if (_sumHidden || (s == null && !_sumLoading && !_sumBusy)) {
      return Align(
        alignment: Alignment.centerLeft,
        child: Padding(
          padding: EdgeInsets.symmetric(horizontal: _pad),
          child: SoftButton(
            label: _sumHidden ? "Show Kevin's summary" : 'Sum up with Kevin',
            onPressed: s != null ? () => setState(() => _sumHidden = false) : _summarize,
          ),
        ),
      );
    }
    if (_sumLoading) {
      return KevinCard(
        margin: margin,
        child: Row(
          children: [
            SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2, color: p.chipInk)),
            const SizedBox(width: 12),
            Text(
              'Kevin is reading the thread…',
              style: TextStyle(fontWeight: FontWeight.w700, color: p.chipInk),
            ),
          ],
        ),
      );
    }
    if (_sumBusy || s == null) {
      return KevinCard(
        margin: margin,
        child: Row(
          children: [
            Expanded(
              child: Text(
                'Kevin is busy right now.',
                style: TextStyle(fontWeight: FontWeight.w700, color: p.chipInk),
              ),
            ),
            TextButton(onPressed: _summarize, child: const Text('Try again')),
          ],
        ),
      );
    }
    final style = TextStyle(fontSize: 14.5, height: 1.4, color: p.ink);
    Widget bullet(InlineSpan span) => Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('•  ', style: style),
          Expanded(child: Text.rich(span, style: style)),
        ],
      ),
    );
    final who = _thread?.messages.last.from.name.split(' ').first ?? '';
    return KevinCard(
      margin: margin,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  "Kevin's summary of ${s.messageCount} message${s.messageCount == 1 ? '' : 's'}",
                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: p.chipInk),
                ),
              ),
              ReportKevinButton(feature: 'Summary', kevinWords: _summaryWords(s)),
              TextButton(
                onPressed: () => setState(() => _sumHidden = true),
                style: TextButton.styleFrom(foregroundColor: p.chipInk, minimumSize: const Size(44, 36)),
                child: const Text('Hide', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13)),
              ),
            ],
          ),
          for (final point in s.points) bullet(TextSpan(text: point)),
          if (s.asksYou != null)
            bullet(
              TextSpan(
                children: [
                  TextSpan(
                    text: who.isEmpty ? 'Asks you: ' : '$who asks you: ',
                    style: const TextStyle(fontWeight: FontWeight.w800),
                  ),
                  TextSpan(text: _lowerFirst(s.asksYou!)),
                ],
              ),
            ),
          const SizedBox(height: 4),
          Text(
            'Made on your home server. Check the messages for details.',
            style: TextStyle(fontSize: 12, color: p.soft),
          ),
        ],
      ),
    );
  }

  /// The summary as plain lines, for a report.
  static String _summaryWords(KevinSummary summary) {
    final lines = [...summary.points];
    if (summary.asksYou != null) lines.add('Asks you: ${summary.asksYou}');
    return lines.join('\n');
  }

  static String _lowerFirst(String s) => s.isEmpty ? s : s[0].toLowerCase() + s.substring(1);

  Widget _suggested() {
    final r = _replies;
    if (r == null || r.isEmpty) return const SizedBox.shrink();
    final p = context.mail;
    return Padding(
      padding: EdgeInsets.fromLTRB(_pad, 12, 0, 0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(left: 4),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    "Kevin's suggested replies. A ${widget.wide ? 'click' : 'tap'} starts your draft.",
                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: p.soft),
                  ),
                ),
                ReportKevinButton(feature: 'Suggested replies', kevinWords: r.join('\n')),
              ],
            ),
          ),
          if (widget.wide)
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [for (final reply in r) SoftButton(label: reply, onPressed: () => _useSuggestion(reply))],
            )
          else
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  for (final reply in r)
                    Padding(
                      padding: const EdgeInsets.only(right: 8),
                      child: SoftButton(label: reply, onPressed: () => _useSuggestion(reply)),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  /// Reply all and Forward, under the last message. The web layout also has
  /// Reply here, to switch its inline box back; the phone has it in the bar.
  Widget _answerButtons(Message last) => Padding(
    padding: EdgeInsets.fromLTRB(_pad, 14, _pad, 0),
    child: Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        if (widget.wide)
          SoftButton(
            label: 'Reply',
            icon: Icons.reply,
            selected: !_replyAll,
            onPressed: () => _answer(last, AnswerKind.reply),
          ),
        SoftButton(
          label: 'Reply all',
          icon: Icons.reply_all,
          selected: _replyAll,
          onPressed: () => _answer(last, AnswerKind.replyAll),
        ),
        SoftButton(label: 'Forward', icon: Icons.forward, onPressed: () => _answer(last, AnswerKind.forward)),
      ],
    ),
  );

  Widget _bottomBar(Message last) {
    final p = context.mail;
    return Container(
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 16),
      decoration: BoxDecoration(
        color: p.bg,
        border: Border(top: BorderSide(color: p.edge)),
      ),
      child: Row(
        children: [
          Expanded(
            child: PillField(hint: 'Ask Kevin about this thread', onSubmitted: (_) => _askKevin()),
          ),
          const SizedBox(width: 8),
          AccentButton(label: 'Reply', icon: Icons.reply, height: 48, onPressed: () => _answer(last, AnswerKind.reply)),
        ],
      ),
    );
  }
}

/// One message: who sent it, to whom, when, and the body. With [api] and
/// HTML, the body keeps the sender's layout (MessageBody); otherwise text.
class MessageCard extends StatelessWidget {
  const MessageCard({super.key, required this.message, this.api, this.onAnswer, this.onToggle, this.collapsed = false});
  final Message message;
  final MailApi? api;

  /// Null where a message is only shown.
  final ValueChanged<AnswerKind>? onAnswer;

  /// Opens or closes an earlier message. Null when it is always open.
  final VoidCallback? onToggle;
  final bool collapsed;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final m = message;
    final others = [
      ...m.to,
      ...m.cc,
    ].where((a) => a.email != m.to.firstOrNull?.email).map((a) => a.name.split(' ').first);
    final to = others.isEmpty ? 'to you' : 'to you and ${others.join(', ')}';
    return MailCard(
      margin: EdgeInsets.zero,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Avatar(m.from),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      m.from.shown,
                      style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: p.ink),
                    ),
                    Text('$to, ${shortDate(m.date)}', style: TextStyle(fontSize: 12, color: p.soft)),
                  ],
                ),
              ),
              // An earlier message has its open/close button here instead.
              if (onAnswer != null && onToggle == null)
                IconButton(
                  tooltip: 'Reply',
                  onPressed: () => onAnswer!(AnswerKind.reply),
                  icon: const Icon(Icons.reply),
                ),
              if (onAnswer != null && !collapsed) _answerMenu(onAnswer!),
              if (onToggle != null)
                IconButton(
                  tooltip: collapsed ? 'Show the whole message' : 'Show less',
                  onPressed: onToggle,
                  icon: Icon(collapsed ? Icons.expand_more : Icons.expand_less),
                ),
            ],
          ),
          const SizedBox(height: 10),
          if (api != null && !collapsed && m.attachments.any((file) => file.isCalendarFile))
            InvitationCard(key: ValueKey('invitation ${m.id}'), api: api!, messageId: m.id),
          _body(context),
          for (final attachment in m.attachments)
            AttachmentRow(key: ValueKey(attachment.id), api: api, messageId: m.id, attachment: attachment),
        ],
      ),
    );
  }

  Widget _answerMenu(ValueChanged<AnswerKind> onChosen) => PopupMenuButton<AnswerKind>(
    tooltip: 'Reply or forward',
    icon: const Icon(Icons.more_vert),
    onSelected: onChosen,
    itemBuilder: (_) => const [
      PopupMenuItem(value: AnswerKind.reply, child: Text('Reply')),
      PopupMenuItem(value: AnswerKind.replyAll, child: Text('Reply all')),
      PopupMenuItem(value: AnswerKind.forward, child: Text('Forward')),
    ],
  );

  /// The sender's layout when there is HTML and room, else the text.
  Widget _body(BuildContext context) {
    final mailApi = api;
    if (mailApi != null && !collapsed && message.bodyHtml != null) {
      return MessageBody(api: mailApi, message: message);
    }
    final style = TextStyle(fontSize: 15, height: 1.5, color: context.mail.ink);
    if (mailApi != null && !collapsed) {
      return LinkedText(
        message.bodyText,
        onLink: (address) => openMailLink(context, mailApi, message, address),
        style: style,
      );
    }
    return SelectableText(
      message.bodyText,
      maxLines: collapsed ? 3 : null,
      onTap: collapsed ? onToggle : null,
      style: style,
    );
  }
}

/// The warning Kevin shows instead of the normal thread when it smells
/// phishing. Links and pictures stay off; replying is off.
class PhishingView extends StatelessWidget {
  const PhishingView({
    super.key,
    required this.api,
    required this.thread,
    required this.onMoved,
    required this.onSafe,
    this.onDelete,
    this.onBack,
    this.wide = false,
  });

  final MailApi api;
  final Thread thread;
  final VoidCallback onMoved, onSafe;

  /// Null for mail that is in Trash already.
  final VoidCallback? onDelete;
  final VoidCallback? onBack;
  final bool wide;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    // The (latest) message Kevin flagged; the warning is about it.
    final m = thread.messages.lastWhere((x) => x.kevin.verdict == Verdict.phishing, orElse: () => thread.messages.last);
    final mark = m.kevin;
    final pad = wide ? 0.0 : 12.0;

    final warning = Container(
      margin: EdgeInsets.symmetric(horizontal: pad),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: p.dangerTint,
        borderRadius: BorderRadius.circular(24),
        border: Border(bottom: BorderSide(color: p.dangerEdge, width: 2)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(Icons.warning_amber_rounded, color: p.dangerInk),
              const SizedBox(width: 10),
              Expanded(
                child: Semantics(
                  header: true,
                  child: Text(
                    'Kevin thinks this is phishing',
                    style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: p.dangerInk),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            '${mark.reason.isEmpty ? 'Something about this message looks like a trick.' : mark.reason} Links and pictures are off.',
            style: TextStyle(fontSize: 14.5, height: 1.4, color: p.ink),
          ),
          if (mark.signals.isNotEmpty) ...[
            const SizedBox(height: 8),
            for (final s in mark.signals)
              Padding(
                padding: const EdgeInsets.only(bottom: 2),
                child: Text(
                  '•  ${signalWords(s)}',
                  style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: p.dangerInk),
                ),
              ),
          ],
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              FilledButton(
                onPressed: () async {
                  final home = thread.labels.contains('Kevin/Spam') ? 'Kevin/Spam' : 'INBOX';
                  final r = await guarded(context, () => api.act(thread.id, 'move', label: 'Kevin/Spam'));
                  if (r != null && context.mounted) {
                    say(
                      context,
                      'Moved to Kevin/Spam',
                      action: 'Undo',
                      onAction: safeUndo(context, () => api.act(thread.id, 'move', label: home)),
                    );
                    onMoved();
                  }
                },
                style: FilledButton.styleFrom(
                  backgroundColor: p.dangerInk,
                  foregroundColor: Colors.white,
                  minimumSize: const Size(44, 44),
                  shape: const StadiumBorder(),
                ),
                child: const Text('Move to Kevin/Spam', style: TextStyle(fontWeight: FontWeight.w800)),
              ),
              OutlinedButton(
                onPressed: () async {
                  final sure = await showDialog<bool>(
                    context: context,
                    builder: (c) => AlertDialog(
                      title: const Text('Mark this as safe?'),
                      content: Text(
                        'Only do this if you know ${m.from.email} really sent it. Senders can be faked. '
                        'Kevin will trust this sender, and links and pictures turn back on.',
                      ),
                      actions: [
                        TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
                        FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text("It's safe")),
                      ],
                    ),
                  );
                  if (sure != true || !context.mounted) return;
                  final r = await guarded(context, () => api.verdict(m.id, 'safe'));
                  if (r != null && context.mounted) {
                    say(context, 'Marked safe. Kevin will remember this sender.');
                    onSafe();
                  }
                },
                style: OutlinedButton.styleFrom(
                  backgroundColor: p.card,
                  foregroundColor: p.ink,
                  side: BorderSide(color: p.edge),
                  minimumSize: const Size(44, 44),
                  shape: const StadiumBorder(),
                ),
                child: const Text("It's safe", style: TextStyle(fontWeight: FontWeight.w800)),
              ),
            ],
          ),
        ],
      ),
    );

    final message = MailCard(
      margin: EdgeInsets.symmetric(horizontal: pad),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Avatar(m.from, unverified: !m.senderVerified),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      m.from.shown,
                      style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: p.ink),
                    ),
                    Text(
                      '${m.from.email}${m.senderVerified ? '' : ', not verified'}',
                      style: TextStyle(
                        fontSize: 12,
                        color: m.senderVerified ? p.soft : p.dangerInk,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ],
                ),
              ),
              Text(shortDate(m.date), style: TextStyle(fontSize: 12, color: p.soft)),
            ],
          ),
          const SizedBox(height: 10),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(vertical: 10),
            decoration: BoxDecoration(color: p.edge.withValues(alpha: 0.5), borderRadius: BorderRadius.circular(12)),
            alignment: Alignment.center,
            child: Text(
              'Pictures are turned off',
              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: p.soft),
            ),
          ),
          const SizedBox(height: 10),
          Text(m.bodyText, style: TextStyle(fontSize: 15, height: 1.5, color: p.ink)),
          for (final l in m.links) ...[
            const SizedBox(height: 10),
            Semantics(
              label: '${l.text}. Link is off',
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                decoration: BoxDecoration(
                  color: p.bg,
                  border: Border.all(color: p.edge),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Row(
                  children: [
                    Icon(Icons.link_off, size: 18, color: p.soft),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        l.text,
                        style: TextStyle(
                          fontWeight: FontWeight.w700,
                          color: p.soft,
                          decoration: TextDecoration.lineThrough,
                        ),
                      ),
                    ),
                    Text(
                      'Link is off',
                      style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: p.dangerInk),
                    ),
                  ],
                ),
              ),
            ),
            if (l.mismatch && l.host != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text.rich(
                  TextSpan(
                    children: [
                      const TextSpan(text: 'The button names one site, but it really goes to '),
                      TextSpan(
                        text: l.host,
                        style: const TextStyle(fontWeight: FontWeight.w800),
                      ),
                      const TextSpan(text: '.'),
                    ],
                  ),
                  style: TextStyle(fontSize: 13, color: p.dangerInk),
                ),
              ),
          ],
        ],
      ),
    );

    return Column(
      children: [
        SizedBox(
          height: 52,
          child: Row(
            children: [
              if (onBack != null) BackButton(onPressed: onBack) else const SizedBox(width: 16),
              const Spacer(),
              if (onDelete != null)
                IconButton(tooltip: 'Delete', icon: const Icon(Icons.delete_outline), onPressed: onDelete),
              KevinVerdictBadge(
                mark: mark,
                onPressed: () => say(context, 'Asking Kevin about one thread is coming later.'),
              ),
              const SizedBox(width: 4),
            ],
          ),
        ),
        Expanded(
          child: ListView(
            padding: wide ? const EdgeInsets.symmetric(horizontal: 24) : EdgeInsets.zero,
            children: [
              warning,
              Padding(
                padding: EdgeInsets.fromLTRB(wide ? 0 : 16, 14, 16, 8),
                child: Text(
                  thread.subject,
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: p.ink),
                ),
              ),
              message,
              const SizedBox(height: 16),
            ],
          ),
        ),
        Container(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 16),
          decoration: BoxDecoration(
            color: p.bg,
            border: Border(top: BorderSide(color: p.edge)),
          ),
          child: Row(
            children: [
              Expanded(
                child: PillField(
                  hint: 'Ask Kevin why he flagged this',
                  onSubmitted: (_) => say(context, 'Asking Kevin about one thread is coming later.'),
                ),
              ),
              const SizedBox(width: 8),
              const AccentButton(label: 'Reply is off', height: 48, onPressed: null),
            ],
          ),
        ),
      ],
    );
  }
}
