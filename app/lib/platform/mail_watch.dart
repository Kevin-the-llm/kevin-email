// Watches the live connection and tells the person about new mail, like
// Gmail's notifications.
//
// Events carry ids, never mail words. On a change the watch asks home for
// the first page of the Inbox and notifies for each unread thread it has
// not told about yet: every one by default, or only what Kevin put under
// "Needs you" when [MailWatch.onlyNeedsYou] is on. Spam never notifies.
// Phishing looks like any other mail but has no Reply button; the warning
// is on the thread screen, where links and pictures are off.
//
// New mail rings as soon as it arrives, before Kevin has read it. When
// Kevin's verdict comes later, spam takes the notification down and
// phishing quietly drops its Reply button. Mail read elsewhere takes it
// down too.
//
// A mailbox that was just added fills with old mail. It stays silent until
// home has read it once.
//
// The picture is the sender's brand logo when home found a verified one
// (BIMI, see server/kevinmail/logos), else the sender's first letter.
//
// On Android this runs in the app's one Flutter engine, which MailService.kt
// keeps alive in the background, so there is one connection and one login.
import 'dart:async';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'app_log.dart';
import 'notifier.dart';

class MailWatch {
  MailWatch({
    required this.api,
    required this.notifier,
    this.settle = const Duration(seconds: 2),
  });

  final MailApi api;
  final MailNotifier notifier;

  /// Events come in bursts (a sync of ten messages): look once after the
  /// burst.
  final Duration settle;

  /// Ring only for mail that needs the person (and phishing), like Gmail's
  /// "high priority only". Off: every new Inbox mail rings.
  bool onlyNeedsYou = false;

  StreamSubscription<MailEvent>? _sub;
  Timer? _timer;
  final _told = <String>{};
  final _toldOrder = <String>[];

  /// Threads with a notification up now, and whether it was shown as
  /// phishing (no Reply button).
  final _showing = <String, bool>{};

  /// Threads a spam mark event named. A look already on its way can bring
  /// back a page from before the mark, so the event's word wins.
  final _spam = <String>{};
  final _spamOrder = <String>[];

  /// Accounts whose old mail is remembered. Mail in any other one is old.
  final _ready = <String>{};

  /// Look at the accounts again: one may have been added or read to the end.
  bool _accountsChanged = true;

  /// The oldest mail on the first page when old mail was last remembered.
  /// Older mail comes onto that page when newer mail leaves it; it is not new.
  DateTime? _oldestRemembered;

  /// Called when the login is gone, so the app can show sign-in.
  void Function()? onSignedOut;

  bool get running => _sub != null;

  /// Start watching. What is in the Inbox now is remembered without a
  /// notification, so starting (or a phone restart) does not ring for old
  /// mail.
  Future<void> start() async {
    if (_sub != null) return;
    logEvent('watch.start');
    await check(quiet: true);
    if (_sub != null) return;
    _sub = api.events().listen(_onEvent, onError: (Object e) {
      if (e is SignInAgain) {
        logEvent('watch.signed_out');
        stop();
        onSignedOut?.call();
      }
    }, onDone: () => _sub = null);
  }

  Future<void> stop() async {
    _timer?.cancel();
    await _sub?.cancel();
    _sub = null;
  }

  void _onEvent(MailEvent e) {
    final id = e.threadId;
    switch (e.type) {
      case 'mark.updated':
        if (id != null) _noteMark(id, e.mark?.verdict);
        _lookSoon();
      case 'account.status':
      case 'resync':
        _accountsChanged = true;
        _lookSoon();
      case 'thread.new':
      case 'thread.updated':
        _lookSoon();
      case 'thread.removed':
        if (id != null) unawaited(_takeDown(id));
    }
  }

  /// Kevin's spam move takes the thread out of the Inbox, so the next look
  /// would not see it: take its notification down here. "Not spam" undoes it.
  void _noteMark(String threadId, Verdict? verdict) {
    if (verdict != Verdict.spam) {
      _spam.remove(threadId);
      return;
    }
    _spam.add(threadId);
    _spamOrder.add(threadId);
    if (_spamOrder.length > 500) _spam.remove(_spamOrder.removeAt(0));
    unawaited(_takeDown(threadId));
  }

  void _lookSoon() {
    _timer?.cancel();
    _timer = Timer(settle, () => unawaited(check()));
  }

  /// Look at the Inbox and notify for what is new.
  Future<void> check({bool quiet = false}) async {
    final Set<String> accountsRead;
    final ThreadPage page;
    try {
      // Asked before the page, so the page has all the old mail they brought.
      accountsRead = await _accountsReadOnce();
      page = await api.threads(MailView.inbox);
    } catch (e) {
      _accountsChanged = true;
      logEvent('watch.check_failed', {'error': e.runtimeType});
      return;
    }
    var shown = 0;
    for (final thread in page.threads) {
      if (_showing.containsKey(thread.id)) await _refreshShown(thread);
      // Once per thread and newest message: a new reply in a thread that
      // already rang rings again (and replaces the old notification).
      final key = '${thread.id}@${thread.lastDate.toIso8601String()}';
      if (_told.contains(key)) continue;
      // Kevin may sort old mail later. That must not make it ring.
      if (!quiet && _wasThereBefore(thread)) {
        _remember(key);
        continue;
      }
      if (!_shouldRing(thread)) continue;
      _remember(key);
      if (quiet) continue;
      await _show(thread);
      shown++;
    }
    if (shown > 0) logEvent('watch.notified', {'count': shown});
    if (_ready.containsAll(accountsRead)) return;
    _ready.addAll(accountsRead);
    if (page.nextCursor != null) _oldestRemembered = page.threads.last.lastDate;
  }

  /// The accounts home has read to the end at least once.
  Future<Set<String>> _accountsReadOnce() async {
    if (!_accountsChanged) return _ready;
    _accountsChanged = false;
    final me = await api.me();
    final read = <String>{};
    for (final account in me.accounts) {
      if (account.lastSync != null) read.add(account.id);
    }
    return read;
  }

  /// True for mail that came with a new account, or is older than the first
  /// page was.
  bool _wasThereBefore(ThreadSummary thread) {
    if (!_ready.contains(thread.accountId)) return true;
    final oldest = _oldestRemembered;
    return oldest != null && thread.lastDate.isBefore(oldest);
  }

  /// True when this unread thread is one the person wants to hear about.
  /// With [onlyNeedsYou], a thread Kevin has not sorted yet waits: it rings
  /// once Kevin puts it under "Needs you".
  bool _shouldRing(ThreadSummary thread) {
    if (!thread.unread || _spam.contains(thread.id)) return false;
    final verdict = thread.kevin.verdict;
    if (verdict == Verdict.spam) return false;
    if (verdict == Verdict.phishing) return true;
    if (!onlyNeedsYou) return true;
    return thread.triage?.priority == Priority.needsYou;
  }

  /// A notification that is up already: take it down when the mail was
  /// read elsewhere or is spam, and quietly drop its Reply button when
  /// Kevin found phishing after it rang.
  Future<void> _refreshShown(ThreadSummary thread) async {
    if (!thread.unread || thread.kevin.verdict == Verdict.spam || _spam.contains(thread.id)) {
      await _takeDown(thread.id);
      return;
    }
    final shownAsPhishing = _showing[thread.id] ?? false;
    if (thread.kevin.verdict == Verdict.phishing && !shownAsPhishing) {
      await _show(thread, quiet: true);
    }
  }

  /// Show [thread] with its sender, subject and picture. A [quiet] one
  /// updates a notification that is already up without ringing again.
  Future<void> _show(ThreadSummary thread, {bool quiet = false}) async {
    final phishing = thread.kevin.verdict == Verdict.phishing;
    final sender = thread.participants.isEmpty ? 'New mail' : thread.participants.first.shown;
    final logo = await api.senderLogo(thread.id);
    await notifier.show(
      threadId: thread.id,
      title: sender,
      text: thread.subject,
      logo: logo,
      letter: firstLetter(sender),
      actions: _actionsFor(phishing),
      quiet: quiet,
    );
    _showing[thread.id] = phishing;
  }

  /// The notification's buttons. Replying to phishing is off everywhere in
  /// the app, so it gets no Reply.
  static List<String> _actionsFor(bool phishing) {
    if (phishing) return const ['archive', 'read'];
    return allActions;
  }

  /// The capital first letter of [name], for the picture when there is no
  /// logo. Null when the name does not start with a letter or digit.
  static String? firstLetter(String name) {
    final trimmed = name.trim();
    if (trimmed.isEmpty) return null;
    final first = String.fromCharCode(trimmed.runes.first).toUpperCase();
    if (!RegExp(r'^[\p{L}\p{N}]$', unicode: true).hasMatch(first)) return null;
    return first;
  }

  Future<void> _takeDown(String threadId) async {
    _showing.remove(threadId);
    await notifier.cancel(threadId);
  }

  void _remember(String key) {
    _told.add(key);
    _toldOrder.add(key);
    if (_toldOrder.length > 500) _told.remove(_toldOrder.removeAt(0));
  }
}
