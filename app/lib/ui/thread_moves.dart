// Where a thread is, and how it gets back there: shared by the lists, the
// open thread, and what is done to several threads at once.
import '../data/mail_api.dart';
import '../data/models.dart';

/// The server sends Gmail's labels as plain words ("inbox"); the fake uses "INBOX".
bool hasAnyLabel(List<String> labels, Set<String> wanted) {
  for (final label in labels) {
    if (wanted.contains(label.toLowerCase())) return true;
  }
  return false;
}

/// Puts a deleted or reported thread back where it was, going by the [labels]
/// it had there, and by when it was [snoozedUntil].
Future<void> putBack(MailApi api, String threadId, List<String> labels, {DateTime? snoozedUntil}) async {
  if (snoozedUntil != null) {
    await api.act(threadId, 'snooze', until: snoozedUntil);
    return;
  }
  if (hasAnyLabel(labels, const {'kevin/spam'})) {
    await api.act(threadId, 'move', label: 'Kevin/Spam');
    return;
  }
  if (hasAnyLabel(labels, const {'inbox'})) {
    await api.act(threadId, 'move', label: 'INBOX');
    return;
  }
  await api.act(threadId, 'archive');
}

/// Takes a mute back, and puts the thread back where it was ([putBack]).
Future<void> undoMute(MailApi api, String threadId, List<String> labels, {DateTime? snoozedUntil}) async {
  await api.act(threadId, 'unmute');
  await putBack(api, threadId, labels, snoozedUntil: snoozedUntil);
}

/// Takes a move to [label] back. A label that the thread had before stays on.
Future<void> undoMove(
  MailApi api,
  String threadId,
  String label,
  List<String> labels, {
  DateTime? snoozedUntil,
}) async {
  if (!labels.contains(label)) await api.act(threadId, 'remove_label', label: label);
  await putBack(api, threadId, labels, snoozedUntil: snoozedUntil);
}

/// The newest message that somebody else wrote, or null in the person's own mail.
Message? newestReceived(Thread thread) {
  for (final message in thread.messages.reversed) {
    if (!hasAnyLabel(message.labels, const {'sent', 'drafts', 'draft'})) return message;
  }
  return null;
}

/// Moves a thread to Kevin/Spam, and tells Kevin why. [verdict] is spam or
/// phishing. Gives the message it was about, which [takeBackReport] needs.
Future<String> report(MailApi api, String threadId, String verdict) async {
  final message = newestReceived(await api.thread(threadId));
  if (message == null) throw const MailRefused("You wrote this yourself, so it can't be reported.");
  await api.verdict(message.id, verdict);
  return message.id;
}

/// Not spam after all. Home moves it to the inbox, so archived mail goes on from there.
Future<void> takeBackReport(
  MailApi api,
  String threadId,
  String messageId,
  List<String> labels, {
  DateTime? snoozedUntil,
}) async {
  await api.verdict(messageId, 'not_spam');
  if (!hasAnyLabel(labels, const {'inbox'})) await putBack(api, threadId, labels, snoozedUntil: snoozedUntil);
}
