// The buttons on a new-mail notification: Archive, Mark as read and Reply,
// like Gmail's. Android (NotificationActions.kt) hands each press to
// [NotificationActions.handle], which calls home with the app's own login.
//
// A press always ends with the notification gone (done) or replaced by one
// that says what went wrong, so nothing is left spinning. A reply that
// could not be sent stays in that notification, so the words are not lost.
import 'dart:async';

import '../data/home_http.dart';
import '../data/mail_api.dart';
import '../data/models.dart';
import 'app_log.dart';
import 'notifier.dart';

class NotificationActions {
  NotificationActions({
    required this.api,
    required this.notifier,
    this.timeout = const Duration(seconds: 20),
  });

  final MailApi api;
  final MailNotifier notifier;

  /// The longest one call to home may take. An expired login once hung a
  /// call, and NotificationActions.kt says it got no answer after 55 s (two
  /// calls and a bit).
  final Duration timeout;

  /// Said when a reply got no answer in time: it may have gone out.
  static const maybeSent = 'No answer from home in time. It may have gone: look in Sent before you send it again.';

  /// Carry out [action] ('archive', 'read' or 'reply') on [threadId].
  /// [replyText] is what the person typed, for 'reply'.
  Future<void> handle(String threadId, String action, {String? replyText}) async {
    logEvent('notification_action.start', {'action': action});
    try {
      await _run(threadId, action, replyText);
      await notifier.cancel(threadId);
      logEvent('notification_action.done', {'action': action});
    } catch (error) {
      logEvent('notification_action.failed', {'action': action, 'error': error.runtimeType});
      await _sayWhatWentWrong(threadId, action, error, replyText);
    }
  }

  Future<void> _run(String threadId, String action, String? replyText) async {
    switch (action) {
      case 'archive':
        await api.act(threadId, 'archive').timeout(timeout);
      case 'read':
        await api.act(threadId, 'read').timeout(timeout);
      case 'reply':
        await _reply(threadId, replyText ?? '');
      default:
        throw ArgumentError.value(action, 'action');
    }
  }

  /// Send [text] to the sender of the newest message, then mark the thread
  /// read, as Gmail does. Phishing never gets a reply.
  Future<void> _reply(String threadId, String text) async {
    if (text.trim().isEmpty) throw ArgumentError.value(text, 'text', 'empty reply');
    final thread = await api.thread(threadId).timeout(timeout);
    if (isPhishing(thread)) throw const MailRefused('Kevin turned replies off for this mail.');
    await _send(replyTo(thread, text));
    await _markReadAfterReply(threadId);
  }

  /// A send with no answer in time may still have gone out, so it never
  /// says "couldn't send": a second try would send it twice.
  Future<void> _send(Outgoing reply) async {
    try {
      await api.send(reply).timeout(timeout);
    } on TimeoutException {
      throw const MailRefused(maybeSent);
    }
  }

  /// The reply is out, so a failed mark-as-read is only logged: saying the
  /// reply failed would get it sent twice.
  Future<void> _markReadAfterReply(String threadId) async {
    try {
      await api.act(threadId, 'read').timeout(const Duration(seconds: 5));
    } catch (error) {
      logEvent('notification_action.read_after_reply_failed', {'error': error.runtimeType});
    }
  }

  /// True when any message in [thread] is phishing, as the thread screen
  /// checks before it offers Reply.
  static bool isPhishing(Thread thread) {
    for (final message in thread.messages) {
      if (message.kevin.verdict == Verdict.phishing) return true;
    }
    return false;
  }

  /// A reply to the sender of [thread]'s newest message only, like Gmail's
  /// notification reply. The text goes as typed.
  static Outgoing replyTo(Thread thread, String text) {
    final newest = thread.messages.last;
    var subject = thread.subject;
    if (!subject.toLowerCase().startsWith('re:')) subject = 'Re: $subject';
    return Outgoing(
      accountId: thread.accountId,
      to: [newest.from],
      subject: subject,
      bodyText: text,
      inReplyTo: newest.id,
    );
  }

  /// Replace the notification with one that says why the press did not
  /// work. It makes no sound, and a tap still opens the thread.
  Future<void> _sayWhatWentWrong(String threadId, String action, Object error, String? replyText) async {
    final doing = _verbFor(action);
    String title = "Couldn't $doing";
    String text = 'Open Kevin Email to try again.';
    if (error is SignInAgain) {
      title = 'Sign in again to $doing';
      text = 'Your Kevin login ran out. Open Kevin Email to sign in.';
    } else if (error is NotHome || error is TimeoutException) {
      text = "Kevin Email couldn't reach home. Open the app to try again.";
    } else if (error is MailRefused) {
      text = error.message;
    }
    if (action == 'reply' && replyText != null && replyText.trim().isNotEmpty) {
      text = '$text\nYour reply: $replyText';
    }
    await notifier.show(threadId: threadId, title: title, text: text, actions: const [], quiet: true);
  }

  static String _verbFor(String action) {
    if (action == 'archive') return 'archive';
    if (action == 'read') return 'mark as read';
    return 'send your reply';
  }
}
