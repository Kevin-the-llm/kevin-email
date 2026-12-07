// Watches the live connection and tells the person about new mail that
// needs them, like Gmail's "high priority only" notifications.
//
// Events carry ids, never mail words. On thread.new the watch asks home for
// the first page of For you and notifies for each unread thread that Kevin
// put under "Needs you" and that it has not told about yet. Spam never
// notifies. Phishing notifies with a warning, never with its subject.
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

  StreamSubscription<MailEvent>? _sub;
  Timer? _timer;
  final _told = <String>{};
  final _toldOrder = <String>[];

  /// Called when the login is gone, so the app can show sign-in.
  void Function()? onSignedOut;

  bool get running => _sub != null;

  /// Start watching. What is in For you now is remembered without a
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
    switch (e.type) {
      case 'thread.new':
      case 'thread.updated':
      case 'mark.updated':
      case 'resync':
        _timer?.cancel();
        _timer = Timer(settle, () => unawaited(check()));
      case 'thread.removed':
        final id = e.threadId;
        if (id != null) unawaited(notifier.cancel(id));
    }
  }

  /// Look at For you and notify for what is new and needs the person.
  Future<void> check({bool quiet = false}) async {
    final ThreadPage page;
    try {
      page = await api.threads(MailView.forYou);
    } catch (e) {
      logEvent('watch.check_failed', {'error': e.runtimeType});
      return;
    }
    var shown = 0;
    for (final t in page.threads) {
      // Once per thread and newest message: a new reply in a thread that
      // already rang rings again (and replaces the old notification).
      final key = '${t.id}@${t.lastDate.toIso8601String()}';
      if (_told.contains(key) || !t.unread) continue;
      final v = t.kevin.verdict;
      if (v == Verdict.spam) continue;
      final needsYou = t.triage?.priority == Priority.needsYou;
      if (!needsYou && v != Verdict.phishing) continue;
      _remember(key);
      if (quiet) continue;
      final who = t.participants.isEmpty ? 'New mail' : t.participants.first.shown;
      await notifier.show(
        threadId: t.id,
        title: v == Verdict.phishing ? 'Kevin: this may be phishing' : who,
        text: v == Verdict.phishing
            ? 'Links and pictures are off. Open it to see why.'
            : t.subject,
      );
      shown++;
    }
    if (shown > 0) logEvent('watch.notified', {'count': shown});
  }

  void _remember(String key) {
    _told.add(key);
    _toldOrder.add(key);
    if (_toldOrder.length > 500) _told.remove(_toldOrder.removeAt(0));
  }
}
