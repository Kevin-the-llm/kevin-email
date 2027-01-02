// The inbox: For you (Needs you, Check first, Can wait), Inbox, Archived, All mail, Unread
// and the other mailboxes. InboxList is shared by the phone screen and the
// web layout's middle pane.
import 'dart:async';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'compose.dart';
import 'links.dart';
import 'look.dart';
import 'nudge_card.dart';
import 'outbox_card.dart';
import 'report.dart';
import 'widgets.dart';

String viewName(MailView v) => switch (v) {
  MailView.forYou => 'For you',
  MailView.inbox => 'Inbox',
  MailView.archived => 'Archived',
  MailView.all => 'All mail',
  MailView.unread => 'Unread',
  MailView.starred => 'Starred',
  MailView.sent => 'Sent',
  MailView.drafts => 'Drafts',
  MailView.kevinSpam => 'Kevin/Spam',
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
    this.selectedId,
    this.header,
  });

  final MailApi api;
  final MailView view;
  final ValueChanged<ThreadSummary> onOpen;

  /// Opens Compose, for the follow-up of a nudge or mail that was not sent.
  final ValueChanged<ComposeSeed> onCompose;
  final String? selectedId;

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
  StreamSubscription<MailEvent>? _sub;

  @override
  void initState() {
    super.initState();
    reload();
    _sub = widget.api.events().listen((_) => reload());
  }

  @override
  void didUpdateWidget(InboxList oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.view != widget.view || oldWidget.api != widget.api) {
      _threads = null;
      reload();
    }
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }

  /// Reads the list again, as far as it was read before.
  Future<void> reload() async {
    final view = widget.view;
    try {
      final page = await readAsFarAs(_threads?.length ?? 0, widget.api, view);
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
      if (!mounted || view != widget.view) return;
      setState(() {
        _threads = page.threads;
        _nextCursor = page.nextCursor;
        _briefing = b;
        _nudges = nudges;
        _unsent = unsent;
        _failed = false;
      });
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
    if (widget.view != MailView.forYou || _nudges.isEmpty) return const [];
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
    final view = widget.view;
    final cursor = _nextCursor;
    final page = await guarded(context, () => widget.api.threads(view, cursor: cursor));
    if (page == null) return false;
    // The list was read again meanwhile: its own last row takes over.
    if (!mounted || view != widget.view || cursor != _nextCursor) return true;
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
        () => widget.api.act(t.id, 'move', label: 'INBOX'),
        then: () {
          if (mounted) reload();
        },
      ),
    );
  }

  /// Archived view: swipe puts the thread back in the inbox (Gmail too).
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
        () => widget.api.act(t.id, 'archive'),
        then: () {
          if (mounted) reload();
        },
      ),
    );
  }

  /// What a swipe does in this view, or null when rows can't be swiped.
  VoidCallback? _swipeAction(ThreadSummary t) {
    if (widget.view == MailView.kevinSpam) return null;
    if (widget.view == MailView.archived) return () => _moveToInbox(t);
    return () => _archive(t);
  }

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
            child: _failed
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
    if (widget.view == MailView.forYou && b != null) {
      children.add(
        Padding(
          padding: const EdgeInsets.only(top: 8, bottom: 4),
          child: BriefingCard(briefing: b),
        ),
      );
    }

    Widget row(ThreadSummary t) => ThreadRow(
      key: ValueKey(t.id),
      thread: t,
      selected: t.id == widget.selectedId,
      onTap: () => widget.onOpen(t),
      onArchive: _swipeAction(t),
      swipeMovesToInbox: widget.view == MailView.archived,
      onQuickAction: t.quickAction == null ? null : () => _quickAction(t, t.quickAction!),
    );

    if (threads.isEmpty) {
      children.addAll(_nudgeSection());
      children.add(
        Padding(
          padding: const EdgeInsets.all(40),
          child: Center(
            child: Text(
              widget.view == MailView.forYou ? 'All caught up.' : 'Nothing in ${viewName(widget.view)}.',
              style: TextStyle(color: p.soft, fontWeight: FontWeight.w700, fontSize: 15),
            ),
          ),
        ),
      );
    } else if (widget.view == MailView.forYou) {
      final check = threads.where(isPhishing).toList();
      final needs = threads.where((t) => !isPhishing(t) && t.triage?.priority == Priority.needsYou).toList();
      final wait = threads.where((t) => !isPhishing(t) && t.triage?.priority != Priority.needsYou).toList();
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

    return RefreshIndicator(
      color: p.accent,
      onRefresh: reload,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), children: children),
    );
  }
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
    this.onArchive,
    this.onQuickAction,
    this.selected = false,
    this.swipeMovesToInbox = false,
  });

  final ThreadSummary thread;
  final VoidCallback onTap;
  final VoidCallback? onArchive, onQuickAction;
  final bool selected;

  /// The swipe says "Move to Inbox" instead of "Archive" (the Archived view).
  final bool swipeMovesToInbox;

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
        Avatar(who, phishing: phishing),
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
      color: selected ? p.tint : Colors.transparent,
      child: InkWell(
        onTap: onTap,
        child: Semantics(
          button: true,
          selected: selected,
          label: '${t.unread ? 'Unread. ' : ''}$name. ${t.subject}',
          child: Padding(padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9), child: body),
        ),
      ),
    );

    if (onArchive != null) {
      tile = Dismissible(
        key: ValueKey('dismiss-${t.id}'),
        direction: DismissDirection.horizontal,
        background: _swipeBg(context, Alignment.centerLeft),
        secondaryBackground: _swipeBg(context, Alignment.centerRight),
        onDismissed: (_) => onArchive!(),
        child: tile,
      );
    }
    return tile;
  }

  /// "To: Dana, Sam" for the person's own mail; null for mail they got.
  static String? _name(List<Address>? recipients) {
    if (recipients == null) return null;
    if (recipients.isEmpty) return 'No recipient yet';
    return 'To: ${recipients.map((person) => person.shown).join(', ')}';
  }

  Widget _swipeBg(BuildContext context, Alignment align) => Container(
    color: context.mail.accent,
    alignment: align,
    padding: const EdgeInsets.symmetric(horizontal: 24),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(swipeMovesToInbox ? Icons.move_to_inbox_outlined : Icons.archive_outlined, color: context.mail.onAccent),
        const SizedBox(width: 8),
        Text(
          swipeMovesToInbox ? 'Move to Inbox' : 'Archive',
          style: TextStyle(color: context.mail.onAccent, fontWeight: FontWeight.w800),
        ),
      ],
    ),
  );
}

/// The For you / Inbox / Archived / Unread chips under the search bar.
class ViewChips extends StatelessWidget {
  const ViewChips({super.key, required this.view, required this.onChanged});
  final MailView view;
  final ValueChanged<MailView> onChanged;

  @override
  Widget build(BuildContext context) {
    final views = [MailView.forYou, MailView.inbox, MailView.archived, MailView.unread];
    if (!views.contains(view)) views.add(view);
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
      child: Row(
        children: [
          for (final v in views)
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: _Chip(label: viewName(v), selected: v == view, onTap: () => onChanged(v)),
            ),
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
