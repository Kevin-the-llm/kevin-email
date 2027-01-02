// The inbox: For you (Needs you, Check first, Can wait), Inbox, Archived, All mail, Unread
// and the other mailboxes. InboxList is shared by the phone screen and the
// web layout's middle pane.
import 'dart:async';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'compose.dart';
import 'current_settings.dart';
import 'labels.dart';
import 'later.dart';
import 'links.dart';
import 'look.dart';
import 'nudge_card.dart';
import 'outbox_card.dart';
import 'report.dart';
import 'selection_bar.dart';
import 'shortcuts.dart';
import 'swipes.dart';
import 'thread_moves.dart';
import 'widgets.dart';

String viewName(MailView v) => switch (v) {
  MailView.forYou => 'For you',
  MailView.inbox => 'Inbox',
  MailView.archived => 'Archived',
  MailView.all => 'All mail',
  MailView.unread => 'Unread',
  MailView.starred => 'Starred',
  MailView.snoozed => 'Snoozed',
  MailView.sent => 'Sent',
  MailView.drafts => 'Drafts',
  MailView.scheduled => 'Scheduled',
  MailView.kevinSpam => 'Kevin/Spam',
  MailView.trash => 'Trash',
};

/// A thread is "check first" when Kevin thinks it is phishing.
bool isPhishing(ThreadSummary t) => t.kevin.verdict == Verdict.phishing;

class InboxList extends StatefulWidget {
  const InboxList({
    super.key,
    required this.api,
    required this.view,
    required this.onOpen,
    required this.onCompose,
    this.label,
    this.labels = const {},
    this.onLabelsChanged,
    this.selectedId,
    this.hasShortcuts = false,
    this.header,
  });

  final MailApi api;
  final MailView view;

  /// Shows the mail with this label instead of [view].
  final MailLabel? label;

  /// The person's labels, by account ([MailApi.labels]).
  final Map<String, List<String>> labels;

  /// There may be a new label.
  final VoidCallback? onLabelsChanged;
  final ValueChanged<ThreadSummary> onOpen;

  /// Opens Compose, for the follow-up of a nudge or mail that was not sent.
  final ValueChanged<ComposeSeed> onCompose;
  final String? selectedId;

  /// Marks the row that the next key is about.
  final bool hasShortcuts;

  /// Shown above the briefing (the web pane puts its search field here).
  final Widget? header;

  @override
  State<InboxList> createState() => InboxListState();
}

class InboxListState extends State<InboxList> {
  List<ThreadSummary>? _threads;

  /// Where the next page starts; null at the end of the list.
  String? _nextCursor;
  Briefing? _briefing;
  List<Nudge> _nudges = const [];

  /// Mail that could not be sent.
  List<OutboxMail> _unsent = const [];
  bool _failed = false;
  bool _needsNewerHome = false;

  /// The ids of the threads that the next tap on the bar is about.
  final _selected = <String>{};

  /// The row that the keyboard is at, by id and by place. When the thread leaves
  /// the list, the one that takes its place is next. Null until a key is pressed.
  String? _keyboardId;
  int _keyboardIndex = 0;

  /// Every thread that changes brings an event. While several do, reading the
  /// list again would show rows that are about to go.
  bool _isChangingMany = false;
  StreamSubscription<MailEvent>? _sub;

  @override
  void initState() {
    super.initState();
    reload();
    _sub = widget.api.events().listen((_) {
      if (!_isChangingMany) reload();
    });
  }

  @override
  void didUpdateWidget(InboxList oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.view != widget.view || oldWidget.label != widget.label || oldWidget.api != widget.api) {
      _threads = null;
      _selected.clear();
      _keyboardId = null;
      _needsNewerHome = false;
      reload();
    }
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }

  Future<ThreadPage> _readPage(String? cursor) {
    final label = widget.label;
    if (label != null) return widget.api.labelled(label, cursor: cursor);
    return widget.api.threads(widget.view, cursor: cursor);
  }

  /// The view whose rules go for this list. A label's mail is like all mail.
  MailView get _view => widget.label == null ? widget.view : MailView.all;

  /// Reads the list again, as far as it was read before.
  Future<void> reload() async {
    final view = _view;
    final label = widget.label;
    try {
      final page = await readAsFarAs(_threads?.length ?? 0, _readPage);
      final unsent = await _readUnsent();
      Briefing? b;
      var nudges = const <Nudge>[];
      if (view == MailView.forYou) {
        nudges = await _readNudges();
        try {
          b = await widget.api.briefing();
        } on NotBuiltYet {
          b = null;
        }
      }
      if (!mounted || view != _view || label != widget.label) return;
      setState(() {
        _threads = page.threads;
        _nextCursor = page.nextCursor;
        _briefing = b;
        _nudges = nudges;
        _unsent = unsent;
        _failed = false;
        final shown = {for (final thread in page.threads) thread.id};
        _selected.removeWhere((id) => !shown.contains(id));
      });
    } on NotBuiltYet {
      if (mounted) setState(() => _needsNewerHome = true);
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {
      if (mounted) setState(() => _failed = true);
    }
  }

  /// The mail itself still shows when the nudges can't be read.
  Future<List<Nudge>> _readNudges() async {
    try {
      return await widget.api.nudges();
    } on SignInAgain {
      rethrow;
    } catch (_) {
      return _nudges;
    }
  }

  /// The mail itself still shows when the outbox can't be read.
  Future<List<OutboxMail>> _readUnsent() async {
    try {
      final waiting = await widget.api.outbox();
      return waiting.where((mail) => mail.needsAttention).toList();
    } on SignInAgain {
      rethrow;
    } catch (_) {
      return _unsent;
    }
  }

  Future<void> _editUnsent(OutboxMail mail) async {
    final seed = await guarded(context, () => takeBack(widget.api, mail.id));
    if (!mounted) return;
    reload();
    if (seed != null) widget.onCompose(seed);
  }

  Future<void> _sendUnsent(OutboxMail mail) async {
    setState(() => _unsent = [..._unsent]..remove(mail));
    await guarded(context, () => widget.api.sendNow(mail.id));
    if (mounted) reload();
  }

  Future<void> _writeFollowUp(Nudge nudge) async {
    final thread = await guarded(context, () => widget.api.thread(nudge.threadId));
    if (thread == null || !mounted) return;
    final sent = thread.messages.where((message) => message.id == nudge.messageId).firstOrNull;
    if (sent == null || _isAnswered(thread, sent)) {
      say(context, 'There is an answer already.');
      reload();
      return;
    }
    widget.onCompose(ComposeSeed.answer(thread, sent, AnswerKind.replyAll, body: nudge.text));
  }

  /// Someone else wrote after [sent]. The person's own drafts don't count.
  bool _isAnswered(Thread thread, Message sent) {
    final later = thread.messages.skip(thread.messages.indexOf(sent) + 1);
    return later.any((message) => message.from.email.toLowerCase() != sent.from.email.toLowerCase());
  }

  Future<void> _dismissNudge(Nudge nudge) async {
    setState(() => _nudges = [..._nudges]..remove(nudge));
    await guarded(context, () => widget.api.dismissNudge(nudge.messageId));
    if (mounted) reload();
  }

  List<Widget> _nudgeSection() {
    if (_view != MailView.forYou || _nudges.isEmpty) return const [];
    return [
      const SectionTitle('No answer yet'),
      for (final nudge in _nudges)
        NudgeCard(
          key: ValueKey('nudge-${nudge.messageId}'),
          nudge: nudge,
          onWrite: () => _writeFollowUp(nudge),
          onDismiss: () => _dismissNudge(nudge),
        ),
    ];
  }

  Future<bool> _loadMore() async {
    final view = _view;
    final label = widget.label;
    final cursor = _nextCursor;
    final page = await guarded(context, () => _readPage(cursor));
    if (page == null) return false;
    // The list was read again meanwhile: its own last row takes over.
    if (!mounted || view != _view || label != widget.label || cursor != _nextCursor) return true;
    setState(() {
      _threads = withNextPage(_threads ?? const [], page.threads);
      _nextCursor = page.nextCursor;
    });
    return true;
  }

  Future<void> _archive(ThreadSummary t) async {
    setState(() => _threads = [...?_threads]..removeWhere((x) => x.id == t.id));
    final done = await guarded(context, () => widget.api.act(t.id, 'archive'));
    if (!mounted) return;
    if (done == null) {
      reload();
      return;
    }
    say(
      context,
      'Archived',
      action: 'Undo',
      onAction: safeUndo(
        context,
        () => _putBack(t),
        then: () {
          if (mounted) reload();
        },
      ),
    );
  }

  /// Archived and Snoozed: swipe puts the thread back in the inbox (Gmail too).
  Future<void> _moveToInbox(ThreadSummary t) async {
    setState(() => _threads = [...?_threads]..removeWhere((x) => x.id == t.id));
    final done = await guarded(context, () => widget.api.act(t.id, 'move', label: 'INBOX'));
    if (!mounted) return;
    if (done == null) {
      reload();
      return;
    }
    say(
      context,
      'Moved to Inbox',
      action: 'Undo',
      onAction: safeUndo(
        context,
        () => _putBack(t),
        then: () {
          if (mounted) reload();
        },
      ),
    );
  }

  Future<void> _putBack(ThreadSummary t) => putBack(widget.api, t.id, t.labels, snoozedUntil: t.snoozedUntil);

  /// Trash view: swipe takes the thread out of Trash. No Undo: it would also
  /// delete the messages of the thread that never were in Trash.
  Future<void> _restore(ThreadSummary t) => _change(
    [t],
    hides: true,
    words: (_) => 'Moved to Inbox',
    change: (thread) => widget.api.act(thread.id, 'restore'),
  );

  /// Changes threads one by one, then says so with one Undo for all of them.
  /// Without [undo] there is nothing to take back.
  Future<void> _change(
    List<ThreadSummary> threads, {
    required bool hides,
    required String Function(int count) words,
    required Future<Object?> Function(ThreadSummary thread) change,
    Future<Object?> Function(ThreadSummary thread)? undo,
  }) async {
    final ids = {for (final thread in threads) thread.id};
    setState(() {
      _selected.clear();
      _isChangingMany = true;
      if (hides) _threads = [...?_threads]..removeWhere((thread) => ids.contains(thread.id));
    });
    final changed = <ThreadSummary>[];
    for (final thread in threads) {
      if (!mounted) return;
      final result = await guarded(context, () => change(thread));
      if (result == null) break;
      changed.add(thread);
    }
    _isChangingMany = false;
    if (!mounted) return;
    reload();
    if (changed.isEmpty) return;
    final isPart = changed.length < threads.length;
    say(
      context,
      isPart ? '${words(changed.length)}. The rest did not work.' : words(changed.length),
      action: undo == null ? null : 'Undo',
      onAction: undo == null ? null : _undoAll(changed, undo),
    );
  }

  VoidCallback _undoAll(List<ThreadSummary> changed, Future<Object?> Function(ThreadSummary thread) undo) => safeUndo(
    context,
    () async {
      for (final thread in changed) {
        await undo(thread);
      }
      return null;
    },
    then: () {
      if (mounted) reload();
    },
  );

  void _toggle(ThreadSummary t) {
    setState(() {
      if (!_selected.remove(t.id)) _selected.add(t.id);
    });
  }

  /// Only the draft goes, not the conversation that it answers.
  Future<bool> _discardDraft(ThreadSummary t) async {
    final draftId = ComposeSeed.draft(await widget.api.thread(t.id))?.draftId;
    if (draftId != null) await widget.api.deleteDraft(draftId);
    return true;
  }

  List<BulkAction> _bulkActionsFor(List<ThreadSummary> chosen) {
    final canLabel = _labelsFor(chosen) != null;
    final readOrUnread = chosen.any((thread) => thread.unread) ? BulkAction.markRead : BulkAction.markUnread;
    return switch (_view) {
      MailView.trash => const [BulkAction.restore],
      MailView.drafts => const [BulkAction.discardDraft],
      MailView.sent => [BulkAction.delete, readOrUnread, if (canLabel) BulkAction.labels],
      _ => [
        if (_isAway) BulkAction.moveToInbox else BulkAction.archive,
        BulkAction.delete,
        readOrUnread,
        if (_view != MailView.kevinSpam) BulkAction.snooze,
        if (canLabel) ...[BulkAction.labels, BulkAction.move],
        ?_muteOrUnmute(chosen),
        BulkAction.reportSpam,
      ],
    };
  }

  /// This view's mail is out of the inbox, so the way back is offered instead of archiving.
  bool get _isAway => _view == MailView.archived || _view == MailView.snoozed;

  /// Null for Kevin/Spam, and for a home server that can't mute.
  BulkAction? _muteOrUnmute(List<ThreadSummary> chosen) {
    if (_view == MailView.kevinSpam || chosen.any((thread) => thread.muted == null)) return null;
    return chosen.every((thread) => thread.muted!) ? BulkAction.unmute : BulkAction.mute;
  }

  /// The labels that fit every chosen thread. Null when their accounts differ or have none.
  List<String>? _labelsFor(List<ThreadSummary> chosen) {
    final accountIds = {for (final thread in chosen) thread.accountId};
    return accountIds.length == 1 ? widget.labels[accountIds.single] : null;
  }

  Future<void> _label(List<ThreadSummary> chosen) async {
    final changes = await askLabels(
      context,
      names: _labelsFor(chosen) ?? const [],
      labelsOfThreads: [for (final thread in chosen) thread.labels],
    );
    if (changes == null || !mounted) return;
    await _change(
      chosen,
      hides: false,
      words: (_) => 'Labels changed',
      change: (thread) async {
        await changeLabels(widget.api, thread.id, changes);
        return true;
      },
      undo: (thread) => changeLabels(widget.api, thread.id, reverseOf(changes, thread.labels)),
    );
    widget.onLabelsChanged?.call();
  }

  Future<void> _moveToLabel(List<ThreadSummary> chosen) async {
    final names = _labelsFor(chosen) ?? const <String>[];
    if (names.isEmpty) {
      say(context, 'There are no labels to move this to.');
      return;
    }
    final name = await askMove(context, names);
    if (name == null || !mounted) return;
    await _change(
      chosen,
      hides: _hidesArchived,
      words: (count) => count == 1 ? 'Moved to $name' : '$count moved to $name',
      change: (thread) => widget.api.act(thread.id, 'move', label: name),
      undo: (thread) => undoMove(widget.api, thread.id, name, thread.labels, snoozedUntil: thread.snoozedUntil),
    );
  }

  Future<void> _snooze(List<ThreadSummary> chosen) async {
    final until = await askSnooze(context);
    if (until == null || !mounted) return;
    await _change(
      chosen,
      hides: const {MailView.forYou, MailView.inbox, MailView.archived}.contains(_view),
      words: (count) => '${count == 1 ? 'Snoozed' : '$count snoozed'} until ${laterTime(until)}',
      change: (thread) => widget.api.act(thread.id, 'snooze', until: until),
      undo: _putBack,
    );
  }

  List<ThreadSummary> get _chosen => [...?_threads?.where((thread) => _selected.contains(thread.id))];

  /// Archived mail is not in this view any more.
  bool get _hidesArchived => const {MailView.forYou, MailView.inbox}.contains(_view);

  Future<void> _changeAll(BulkAction action, List<ThreadSummary> chosen) {
    final api = widget.api;
    switch (action) {
      case BulkAction.archive:
        return _change(
          chosen,
          hides: _hidesArchived,
          words: (count) => '$count archived',
          change: (thread) => api.act(thread.id, 'archive'),
          undo: _putBack,
        );
      case BulkAction.moveToInbox:
        return _change(
          chosen,
          hides: true,
          words: (count) => '$count moved to Inbox',
          change: (thread) => api.act(thread.id, 'move', label: 'INBOX'),
          undo: _putBack,
        );
      case BulkAction.restore:
        return _change(
          chosen,
          hides: true,
          words: (count) => '$count moved to Inbox',
          change: (thread) => api.act(thread.id, 'restore'),
        );
      case BulkAction.discardDraft:
        return _change(
          chosen,
          hides: true,
          words: (count) => count == 1 ? 'Draft discarded' : '$count drafts discarded',
          change: _discardDraft,
        );
      case BulkAction.delete:
        return _change(
          chosen,
          hides: true,
          words: (count) => '$count deleted',
          change: (thread) => api.act(thread.id, 'trash'),
          undo: _putBack,
        );
      case BulkAction.markRead:
        return _change(
          chosen,
          hides: false,
          words: (count) => '$count marked read',
          change: (thread) => api.act(thread.id, 'read'),
        );
      case BulkAction.markUnread:
        return _change(
          chosen,
          hides: false,
          words: (count) => '$count marked unread',
          change: (thread) => api.act(thread.id, 'unread'),
        );
      case BulkAction.snooze:
        return _snooze(chosen);
      case BulkAction.labels:
        return _label(chosen);
      case BulkAction.move:
        return _moveToLabel(chosen);
      case BulkAction.mute:
        return _change(
          chosen,
          hides: _hidesArchived,
          words: (count) => '$count muted',
          change: (thread) => api.act(thread.id, 'mute'),
          undo: (thread) => undoMute(api, thread.id, thread.labels, snoozedUntil: thread.snoozedUntil),
        );
      case BulkAction.unmute:
        return _change(
          chosen,
          hides: false,
          words: (count) => '$count unmuted',
          change: (thread) => api.act(thread.id, 'unmute'),
        );
      case BulkAction.reportSpam:
        final reported = <String, String>{};
        return _change(
          chosen,
          hides: true,
          words: (count) => '$count reported as spam',
          change: (thread) async => reported[thread.id] = await report(api, thread.id, 'spam'),
          undo: (thread) =>
              takeBackReport(api, thread.id, reported[thread.id]!, thread.labels, snoozedUntil: thread.snoozedUntil),
        );
    }
  }

  /// The threads in the order of the rows. For you lists them in groups.
  List<ThreadSummary> get _rows {
    final threads = _threads ?? const <ThreadSummary>[];
    if (_view != MailView.forYou) return threads;
    return [..._needsYou(threads), ...threads.where(isPhishing), ..._canWait(threads)];
  }

  static Iterable<ThreadSummary> _needsYou(List<ThreadSummary> threads) =>
      threads.where((t) => !isPhishing(t) && t.triage?.priority == Priority.needsYou);

  static Iterable<ThreadSummary> _canWait(List<ThreadSummary> threads) =>
      threads.where((t) => !isPhishing(t) && t.triage?.priority != Priority.needsYou);

  /// The thread that the keyboard is at.
  ThreadSummary? get _atKeyboard {
    final rows = _rows;
    if (_keyboardId == null || rows.isEmpty) return null;
    final known = rows.where((thread) => thread.id == _keyboardId).firstOrNull;
    return known ?? rows[_keyboardIndex.clamp(0, rows.length - 1)];
  }

  void _putKeyboardAt(ThreadSummary thread) => setState(() {
    _keyboardId = thread.id;
    _keyboardIndex = _rows.indexOf(thread);
  });

  void _open(ThreadSummary thread) {
    _putKeyboardAt(thread);
    widget.onOpen(thread);
  }

  /// Goes [step] rows down, or up. Beside an open thread the next one opens.
  void _moveKeyboard(int step) {
    final rows = _rows;
    if (rows.isEmpty) return;
    final at = _atKeyboard;
    // The open thread left the list, so the row at its place is the next one.
    final hasLeft = at != null && at.id != _keyboardId;
    var index = at == null ? 0 : rows.indexOf(at) + step;
    if (hasLeft && step > 0) index = rows.indexOf(at);
    if (index < 0 || index >= rows.length) return;
    if (widget.selectedId == null) {
      _putKeyboardAt(rows[index]);
    } else {
      _open(rows[index]);
    }
  }

  void _select(bool Function(ThreadSummary thread) isWanted) => setState(() {
    _selected.clear();
    for (final thread in _rows) {
      if (isWanted(thread)) _selected.add(thread.id);
    }
  });

  Future<void> _star(List<ThreadSummary> chosen) {
    final adds = chosen.any((thread) => !thread.starred);
    return _change(
      chosen,
      hides: false,
      words: (count) => adds ? '$count starred' : '$count unstarred',
      change: (thread) => widget.api.act(thread.id, adds ? 'star' : 'unstar'),
    );
  }

  bool get hasSelection => _selected.isNotEmpty;

  /// The keys that go through the list and select in it.
  KeyActions get listKeys => {
    'j': () => _moveKeyboard(1),
    'k': () => _moveKeyboard(-1),
    'N': reload,
    '* a': () => _select((_) => true),
    '* n': () => _select((_) => false),
    '* r': () => _select((thread) => !thread.unread),
    '* u': () => _select((thread) => thread.unread),
    '* s': () => _select((thread) => thread.starred),
    '* t': () => _select((thread) => !thread.starred),
    if (_atKeyboard case final thread?) 'x': () => _toggle(thread),
  };

  /// The keys that change the selected threads, or else the one that the
  /// keyboard is at. They do what the bar above the list does.
  KeyActions get changeKeys {
    final at = _atKeyboard;
    final chosen = hasSelection ? _chosen : [?at];
    if (chosen.isEmpty) return const {};
    final possible = _bulkActionsFor(chosen);
    const keys = {
      'e': BulkAction.archive,
      '#': BulkAction.delete,
      'b': BulkAction.snooze,
      'l': BulkAction.labels,
      'v': BulkAction.move,
      '!': BulkAction.reportSpam,
    };
    return {
      for (final MapEntry(key: key, value: action) in keys.entries)
        if (possible.contains(action)) key: () => _changeAll(action, chosen),
      if (_muteOrUnmute(chosen) case final action? when possible.contains(action))
        'm': () => _changeAll(action, chosen),
      if (_view != MailView.trash && _view != MailView.drafts) ...{
        'I': () => _changeAll(BulkAction.markRead, chosen),
        'U': () => _changeAll(BulkAction.markUnread, chosen),
        's': () => _star(chosen),
      },
      if (at != null) ...{'o': () => _open(at), 'Enter': () => _open(at)},
    };
  }

  /// What the person's [choice] of swipe does to a row in this view, or null
  /// when the row can't be swiped that way.
  RowSwipe? _swipe(ThreadSummary t, Swipe choice) {
    if (_view == MailView.kevinSpam || _selected.isNotEmpty) return null;
    return switch (choice) {
      Swipe.none => null,
      Swipe.archive => _archiveSwipe(t),
      Swipe.delete => _deleteSwipe(t),
      Swipe.readUnread => _readUnreadSwipe(t),
      // Mail in Trash and drafts can't wait or be filed.
      Swipe.move || Swipe.snooze when _view == MailView.trash || _view == MailView.drafts => null,
      Swipe.move => RowSwipe(
        name: 'Move to',
        icon: Icons.drive_file_move_outline,
        run: () => _moveToLabel([t]),
      ),
      Swipe.snooze => RowSwipe(name: 'Snooze', icon: Icons.schedule, run: () => _snooze([t])),
    };
  }

  /// Out of the inbox already: the swipe takes it back there.
  RowSwipe _archiveSwipe(ThreadSummary t) {
    if (_view == MailView.trash) return _toInboxSwipe(() => _restore(t));
    if (_isAway) return _toInboxSwipe(() => _moveToInbox(t));
    return RowSwipe(name: 'Archive', icon: Icons.archive_outlined, leavesAtOnce: true, run: () => _archive(t));
  }

  RowSwipe _toInboxSwipe(Future<void> Function() run) =>
      RowSwipe(name: 'Move to Inbox', icon: Icons.move_to_inbox_outlined, leavesAtOnce: true, run: run);

  /// Nothing deletes mail for good here, so in Trash this is the way back too.
  RowSwipe _deleteSwipe(ThreadSummary t) {
    if (_view == MailView.trash) return _toInboxSwipe(() => _restore(t));
    final isDraft = _view == MailView.drafts;
    return RowSwipe(
      name: isDraft ? 'Discard draft' : 'Delete',
      icon: Icons.delete_outline,
      leavesAtOnce: true,
      run: () => _changeAll(isDraft ? BulkAction.discardDraft : BulkAction.delete, [t]),
    );
  }

  RowSwipe _readUnreadSwipe(ThreadSummary t) => RowSwipe(
    name: t.unread ? 'Mark as read' : 'Mark as unread',
    icon: t.unread ? Icons.mark_email_read_outlined : Icons.mark_email_unread_outlined,
    run: () => _changeAll(t.unread ? BulkAction.markRead : BulkAction.markUnread, [t]),
  );

  Future<void> _quickAction(ThreadSummary t, QuickAction a) async {
    final link = webLink(a.url ?? '');
    if (link == null) return;
    final sender = t.participants.firstOrNull?.email ?? '';
    String? warning;
    // A tracking address is the carrier's own, made at home from the number.
    final isChosenBySender = a.kind != 'track_package';
    if (isChosenBySender && sender.isNotEmpty && siteOf(link.host) != siteOf(sender)) {
      warning = "That isn't the sender's site (${siteOf(sender)}). Only go on if you expected this.";
    }
    await askThenOpen(context, title: a.label, link: link, warning: warning);
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final threads = _threads;
    final children = <Widget>[?widget.header];

    if (threads == null) {
      children.add(
        Padding(
          padding: const EdgeInsets.all(32),
          child: Center(
            child: _needsNewerHome
                ? Text(
                    'Your home server needs an update before it can show this.',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: p.soft, fontWeight: FontWeight.w700),
                  )
                : _failed
                ? Column(
                    children: [
                      Text(
                        "Can't reach home right now.",
                        style: TextStyle(color: p.soft, fontWeight: FontWeight.w700),
                      ),
                      const SizedBox(height: 8),
                      SoftButton(label: 'Try again', onPressed: reload),
                    ],
                  )
                : CircularProgressIndicator(color: p.accent),
          ),
        ),
      );
      return ListView(children: children);
    }

    for (final mail in _unsent) {
      children.add(
        OutboxCard(
          key: ValueKey('unsent-${mail.id}'),
          mail: mail,
          onEdit: () => _editUnsent(mail),
          onSendNow: () => _sendUnsent(mail),
        ),
      );
    }

    final b = _briefing;
    if (_view == MailView.forYou && b != null) {
      children.add(
        Padding(
          padding: const EdgeInsets.only(top: 8, bottom: 4),
          child: BriefingCard(briefing: b),
        ),
      );
    }

    final settings = CurrentSettings.of(context);
    final atKeyboard = widget.hasShortcuts ? _atKeyboard : null;
    Widget row(ThreadSummary t) => ThreadRow(
      key: ValueKey(t.id),
      isAtKeyboard: t.id == atKeyboard?.id,
      thread: t,
      selected: t.id == widget.selectedId,
      isChosen: _selected.contains(t.id),
      onTap: () => _selected.isEmpty ? _open(t) : _toggle(t),
      onSelect: () => _toggle(t),
      swipeLeft: _swipe(t, settings?.swipeLeft ?? Swipe.archive),
      swipeRight: _swipe(t, settings?.swipeRight ?? Swipe.archive),
      labelNames: _labelsOn(t),
      onQuickAction: t.quickAction == null ? null : () => _quickAction(t, t.quickAction!),
    );

    if (threads.isEmpty) {
      children.addAll(_nudgeSection());
      children.add(
        Padding(
          padding: const EdgeInsets.all(40),
          child: Center(
            child: Text(
              _view == MailView.forYou ? 'All caught up.' : 'Nothing in ${widget.label?.name ?? viewName(_view)}.',
              style: TextStyle(color: p.soft, fontWeight: FontWeight.w700, fontSize: 15),
            ),
          ),
        ),
      );
    } else if (_view == MailView.forYou) {
      final check = threads.where(isPhishing).toList();
      final needs = _needsYou(threads).toList();
      final wait = _canWait(threads).toList();
      void addGroup(String title, List<ThreadSummary> group) {
        if (group.isEmpty) return;
        children.add(SectionTitle(title));
        children.addAll(group.map(row));
      }

      addGroup('Needs you', needs);
      addGroup('Check first', check);
      children.addAll(_nudgeSection());
      addGroup('Can wait', wait);
    } else {
      children.addAll(threads.map(row));
    }
    final next = _nextCursor;
    if (next != null) children.add(LoadMoreRow(key: ValueKey('more-$next'), load: _loadMore));
    children.add(const SizedBox(height: 96)); // room under the Compose button

    final list = RefreshIndicator(
      color: p.accent,
      onRefresh: reload,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), children: children),
    );
    // Back leaves the selection before it leaves the app.
    return PopScope(
      canPop: _selected.isEmpty,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) setState(_selected.clear);
      },
      child: Column(
        children: [
          if (_selected.isNotEmpty) _selectionBar(threads),
          Expanded(child: list),
        ],
      ),
    );
  }

  /// The thread's own labels, without the one that the list is for.
  List<String> _labelsOn(ThreadSummary t) =>
      ownLabels(t.labels, widget.labels[t.accountId] ?? const [])..remove(widget.label?.name);

  Widget _selectionBar(List<ThreadSummary> threads) => SelectionBar(
    count: _selected.length,
    actions: _bulkActionsFor(_chosen),
    onAction: (action) => _changeAll(action, _chosen),
    onSelectAll: () => setState(() => _selected.addAll(threads.map((thread) => thread.id))),
    onClose: () => setState(_selected.clear),
  );
}

class BriefingCard extends StatelessWidget {
  const BriefingCard({super.key, required this.briefing});
  final Briefing briefing;

  String get _words {
    if (briefing.text.isNotEmpty) return briefing.text;
    String n(int count, String one, String many) => count == 1 ? '1 $one' : '$count $many';
    return '${n(briefing.needsYou, 'email needs', 'emails need')} you today. '
        '${briefing.canWait} can wait, and ${briefing.spam} went to Kevin/Spam.';
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return KevinCard(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const KevinOctopus(),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  "Kevin's briefing, ${clockTime(briefing.madeAt)}",
                  style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: p.chipInk),
                ),
                const SizedBox(height: 2),
                Text(
                  _words,
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, height: 1.35, color: p.ink),
                ),
              ],
            ),
          ),
          // Without Kevin's text the briefing is only counts, with nothing to report.
          if (briefing.text.isNotEmpty) ReportKevinButton(feature: 'Briefing', kevinWords: briefing.text),
        ],
      ),
    );
  }
}

/// One thread in a list: who, when, subject, and Kevin's mark.
class ThreadRow extends StatelessWidget {
  const ThreadRow({
    super.key,
    required this.thread,
    required this.onTap,
    this.swipeLeft,
    this.swipeRight,
    this.onQuickAction,
    this.onSelect,
    this.isChosen = false,
    this.labelNames = const [],
    this.selected = false,
    this.isAtKeyboard = false,
  });

  final ThreadSummary thread;
  final VoidCallback onTap;
  final VoidCallback? onQuickAction;

  /// Null when the row can't be swiped that way.
  final RowSwipe? swipeLeft, swipeRight;

  /// A long press, or a tap on the picture: chooses the thread together with others.
  final VoidCallback? onSelect;
  final bool isChosen;
  final List<String> labelNames;

  /// This thread is open beside the list.
  final bool selected;

  /// The next key is about this row.
  final bool isAtKeyboard;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final t = thread;
    final phishing = isPhishing(t);
    final sender = t.participants.isEmpty ? const Address(email: '?') : t.participants.first;
    final who = t.recipients?.firstOrNull ?? sender;
    final name = _name(t.recipients) ?? sender.shown;
    final mark = phishing
        ? Pill(
            t.triage?.why.isNotEmpty == true ? t.triage!.why : 'Possible phishing, links are off',
            kind: PillKind.danger,
          )
        : t.kevin.verdict == Verdict.spam
        ? Pill(t.kevin.reason.isEmpty ? 'Kevin thinks this is spam' : t.kevin.reason, kind: PillKind.danger)
        : t.triage?.todo != null
        ? Pill(t.triage!.todo!)
        : (t.triage?.priority == Priority.needsYou && (t.triage?.why.isNotEmpty ?? false))
        ? Pill(t.triage!.why)
        : null;
    final bold = t.unread ? FontWeight.w800 : FontWeight.w700;

    final body = Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _picture(p, who, phishing),
        const SizedBox(width: 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.baseline,
                textBaseline: TextBaseline.alphabetic,
                children: [
                  Expanded(
                    child: Text(
                      t.messageCount > 1 ? '$name (${t.messageCount})' : name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontWeight: bold, fontSize: 15, color: p.ink),
                    ),
                  ),
                  if (t.starred)
                    Padding(
                      padding: const EdgeInsets.only(right: 4),
                      child: Icon(Icons.star_rounded, size: 16, color: p.warnInk),
                    ),
                  if (t.hasAttachment)
                    Padding(
                      padding: const EdgeInsets.only(right: 4),
                      child: Icon(Icons.attach_file, size: 15, color: p.soft),
                    ),
                  Text(shortDate(t.lastDate), style: TextStyle(fontSize: 12, color: p.soft)),
                ],
              ),
              Text(
                t.subject.isEmpty ? '(no subject)' : t.subject,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 14,
                  fontWeight: t.unread ? FontWeight.w700 : FontWeight.w400,
                  color: mark == null && !t.unread ? p.soft : p.ink,
                ),
              ),
              if (mark == null && t.unread)
                Text(
                  t.snippet,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 13.5, color: p.soft),
                ),
              if (mark != null) Padding(padding: const EdgeInsets.only(top: 4), child: mark),
              if (t.snoozedUntil != null)
                Padding(padding: const EdgeInsets.only(top: 4), child: SnoozedNote(t.snoozedUntil!)),
              if (t.muted ?? false) const Padding(padding: EdgeInsets.only(top: 4), child: MutedNote()),
              if (labelNames.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 4), child: LabelChips(labelNames)),
            ],
          ),
        ),
        if (t.quickAction != null && onQuickAction != null) ...[
          const SizedBox(width: 8),
          Pill(t.quickAction!.label, kind: PillKind.plain, onTap: onQuickAction),
        ],
      ],
    );

    Widget tile = Material(
      color: selected || isChosen ? p.tint : Colors.transparent,
      child: InkWell(
        onTap: onTap,
        onLongPress: onSelect,
        child: Semantics(
          button: true,
          selected: selected || isChosen,
          label: '${t.unread ? 'Unread. ' : ''}$name. ${t.subject}',
          child: Padding(padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9), child: body),
        ),
      ),
    );

    if (isAtKeyboard) tile = _KeyboardMark(child: tile);
    final direction = _swipeDirection;
    if (direction == null) return tile;
    return Dismissible(
      key: ValueKey('dismiss-${t.id}'),
      direction: direction,
      background: _swipeBg(context, swipeRight ?? swipeLeft!, Alignment.centerLeft),
      secondaryBackground: _swipeBg(context, swipeLeft ?? swipeRight!, Alignment.centerRight),
      confirmDismiss: _runIfItStays,
      onDismissed: (direction) => _swipeTo(direction).run(),
      child: tile,
    );
  }

  /// The ways that the row can be swiped, or null when there is none.
  DismissDirection? get _swipeDirection {
    if (swipeLeft != null && swipeRight != null) return DismissDirection.horizontal;
    if (swipeLeft != null) return DismissDirection.endToStart;
    if (swipeRight != null) return DismissDirection.startToEnd;
    return null;
  }

  RowSwipe _swipeTo(DismissDirection direction) =>
      direction == DismissDirection.startToEnd ? swipeRight! : swipeLeft!;

  /// True when the row may slide away. Otherwise does the swipe, and the row slides back.
  Future<bool> _runIfItStays(DismissDirection direction) async {
    final swipe = _swipeTo(direction);
    if (swipe.leavesAtOnce) return true;
    await swipe.run();
    return false;
  }

  /// The sender's picture, or a check mark while the thread is chosen.
  Widget _picture(MailPalette p, Address who, bool phishing) {
    final picture = isChosen
        ? CircleAvatar(
            radius: 20,
            backgroundColor: p.accent,
            child: Icon(Icons.check, color: p.onAccent),
          )
        : Avatar(who, phishing: phishing);
    if (onSelect == null) return picture;
    return Tooltip(
      message: isChosen ? 'Unselect' : 'Select',
      excludeFromSemantics: true,
      child: InkWell(
        customBorder: const CircleBorder(),
        onTap: onSelect,
        // A screen reader has the long press on the row for this.
        excludeFromSemantics: true,
        child: picture,
      ),
    );
  }

  /// "To: Dana, Sam" for the person's own mail; null for mail they got.
  static String? _name(List<Address>? recipients) {
    if (recipients == null) return null;
    if (recipients.isEmpty) return 'No recipient yet';
    return 'To: ${recipients.map((person) => person.shown).join(', ')}';
  }

  Widget _swipeBg(BuildContext context, RowSwipe swipe, Alignment align) => Container(
    color: context.mail.accent,
    alignment: align,
    padding: const EdgeInsets.symmetric(horizontal: 24),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(swipe.icon, color: context.mail.onAccent),
        const SizedBox(width: 8),
        Text(
          swipe.name,
          style: TextStyle(color: context.mail.onAccent, fontWeight: FontWeight.w800),
        ),
      ],
    ),
  );
}

/// A line beside the row that the keyboard is at. Scrolls the row into view.
class _KeyboardMark extends StatefulWidget {
  const _KeyboardMark({required this.child});
  final Widget child;

  @override
  State<_KeyboardMark> createState() => _KeyboardMarkState();
}

class _KeyboardMarkState extends State<_KeyboardMark> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _scrollIntoView());
  }

  /// Each call moves the list only when the row is out of view on that side.
  void _scrollIntoView() {
    if (!mounted) return;
    Scrollable.ensureVisible(context, alignmentPolicy: ScrollPositionAlignmentPolicy.keepVisibleAtEnd);
    Scrollable.ensureVisible(context, alignmentPolicy: ScrollPositionAlignmentPolicy.keepVisibleAtStart);
  }

  @override
  Widget build(BuildContext context) => DecoratedBox(
    position: DecorationPosition.foreground,
    decoration: BoxDecoration(
      border: Border(left: BorderSide(color: context.mail.accent, width: 3)),
    ),
    child: widget.child,
  );
}

/// The For you / Inbox / Archived / Unread chips under the search bar.
class ViewChips extends StatelessWidget {
  const ViewChips({super.key, required this.view, required this.onChanged, this.label});
  final MailView view;

  /// Open instead of [view], with a chip of its own at the end.
  final MailLabel? label;
  final ValueChanged<MailView> onChanged;

  @override
  Widget build(BuildContext context) {
    final views = [MailView.forYou, MailView.inbox, MailView.archived, MailView.unread];
    if (!views.contains(view) && label == null) views.add(view);
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
      child: Row(
        children: [
          for (final v in views)
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: _Chip(label: viewName(v), selected: v == view && label == null, onTap: () => onChanged(v)),
            ),
          if (label != null) _Chip(label: label!.name, selected: true, onTap: () {}),
        ],
      ),
    );
  }
}

class _Chip extends StatelessWidget {
  const _Chip({required this.label, required this.selected, required this.onTap});
  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Semantics(
      selected: selected,
      button: true,
      child: TextButton(
        onPressed: onTap,
        style: TextButton.styleFrom(
          minimumSize: const Size(44, 36),
          padding: const EdgeInsets.symmetric(horizontal: 16),
          backgroundColor: selected ? p.accent : p.card,
          foregroundColor: selected ? p.onAccent : p.ink,
          shape: StadiumBorder(side: BorderSide(color: selected ? p.accent : p.edge)),
          textStyle: TextStyle(
            fontFamily: mailFont,
            fontWeight: selected ? FontWeight.w800 : FontWeight.w700,
            fontSize: 14,
          ),
        ),
        child: Text(label),
      ),
    );
  }
}

/// The last two labels of a host or an address's domain, e.g. example.com.
/// Rough on purpose (no public-suffix list): it only decides when to warn.
String siteOf(String hostOrEmail) {
  final host = hostOrEmail.contains('@') ? hostOrEmail.split('@').last : hostOrEmail;
  final parts = host.toLowerCase().split('.').where((s) => s.isNotEmpty).toList();
  return parts.length <= 2 ? parts.join('.') : parts.sublist(parts.length - 2).join('.');
}
