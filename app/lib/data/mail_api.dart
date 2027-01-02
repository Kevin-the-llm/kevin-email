// The seam between the screens and the data layer.
//
// SHARED CONTRACT. One method per call in shared/api/openapi.yaml that the
// screens need. HttpMailApi implements it over HTTPS to the mail service;
// FakeMailApi stands in for it in widget tests.
import 'dart:typed_data';

import 'models.dart';

/// Kevin could not answer right now (the API's 503). Show "Kevin is busy".
class KevinBusy implements Exception {
  const KevinBusy();
}

/// The login expired (the API's 401). Show the sign-in screen.
class SignInAgain implements Exception {
  const SignInAgain();
}

/// The server has this call but not the feature yet (the API's 501, or the
/// briefing's 404 before the first one). Show "coming later".
class NotBuiltYet implements Exception {
  const NotBuiltYet();
}

/// The provider or the server refused (the API's 422 or 502). [message] is
/// the API's Error.message, safe to show.
class MailRefused implements Exception {
  const MailRefused(this.message);
  final String message;
  @override
  String toString() => message;
}

/// The draft that a message became when it was taken back.
class TakenBack {
  const TakenBack({required this.draftId, required this.threadId});
  final String draftId, threadId;
}

enum MailView { forYou, inbox, archived, all, unread, starred, snoozed, sent, drafts, scheduled, kevinSpam, trash }

abstract class MailApi {
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor});
  /// The person's own Gmail labels, by account. An account without labels, like
  /// plain IMAP, is not in it.
  Future<Map<String, List<String>>> labels();

  /// One page of the threads with [label], newest first.
  Future<ThreadPage> labelled(MailLabel label, {String? cursor});

  /// Leaves out what was deleted from the thread. With [trash], gives only that.
  Future<Thread> thread(String threadId, {bool trash = false});

  /// The newest sender's brand logo as PNG bytes, for the notification.
  /// Null when the sender has no verified logo or home can't say.
  Future<Uint8List?> senderLogo(String threadId);

  /// Which thread a message is in. Throws [MailRefused] when the email is gone.
  Future<String> threadOfMessage(String messageId);

  /// Makes a task in Kevin Tasks that links back to the thread. When there is an
  /// open one already, that one is the answer, unless [again]. Throws
  /// [MailRefused] with what the person can do.
  Future<EmailTask> makeTask(String threadId, {bool again = false});

  /// Takes back a task that [makeTask] made.
  Future<void> deleteTask(String taskId);

  /// archive, trash, star, unstar, read, unread, move, add_label, remove_label,
  /// restore (out of Trash, to the inbox), snooze (away from the inbox, and back
  /// at [until]), mute (archive, and new answers skip the inbox), unmute.
  Future<ThreadSummary> act(String threadId, String action, {String? label, DateTime? until});

  /// not_spam, safe, spam, phishing.
  Future<KevinMark> verdict(String messageId, String verdict);

  /// One picture of a message, fetched by the home server so the sender
  /// never sees the phone. [index] counts the pictures of bodyHtml in order
  /// (lib/ui/mail_html.dart).
  Future<MailImage> messageImage(String messageId, int index);

  /// One file that came with a message.
  Future<Uint8List> attachment(String messageId, String attachmentId);

  /// The invitation in a message, or null without one and at a home without
  /// Kevin Calendar.
  Future<Invitation?> invitation(String messageId);

  /// accepted, tentative, declined. Tells the organizer, with [note].
  Future<void> answerInvitation(String messageId, String answer, {String note = ''});

  /// Always (or no longer) show pictures from this message's sender.
  /// Throws [MailRefused] for spam or a sender the mail server didn't prove.
  Future<void> setSenderImages(String messageId, {required bool always});

  /// The senders the person blocks, the last one blocked first. Throws
  /// [NotBuiltYet] on an older server.
  Future<List<BlockedSender>> blockedSenders();

  /// Sends a sender's new mail to Kevin/Spam, or no longer. Throws
  /// [MailRefused] for the person's own address, and on an older server.
  Future<void> setBlocked(String email, {required bool isBlocked});

  /// Who sends the person list mail. Throws [NotBuiltYet] on an older server.
  Future<SubscriptionList> subscriptions();

  /// Asks a sender to take the person off its list. Null when that is done, else
  /// the sender's page where the person has to do it. Throws [NotBuiltYet] when
  /// home can't ask, and [MailRefused] when the sender gives no safe way.
  Future<String?> unsubscribe(String accountId, String email);

  Future<KevinSummary> summarize(String threadId);
  Future<List<String>> suggestReplies(String threadId);

  /// Flights, stays, tables and tickets in a thread. Kevin may have to read
  /// the mail for it, which takes a while.
  Future<BookingList> bookings(String threadId);

  /// instruction: write, shorter, friendlier, more_formal.
  Future<String> write(String instruction, {String? prompt, String? draft, String? threadId});
  Future<List<Map<String, dynamic>>> proofread(String text);

  Future<Settings> settings();
  Future<Settings> saveSettings(Settings settings);
  Future<Connection> connection();

  /// Whether Kevin remembers things from the person's mail.
  Future<KevinMemory> kevinMemory();

  /// Turns that on or off, and gives how it is now. Throws [MailRefused] for a
  /// login that several people share.
  Future<KevinMemory> changeKevinMemory({required bool isOn});

  /// Who is signed in, and their mail accounts (GET /v1/me).
  Future<Me> me();

  /// Throws [MailRefused] when the provider refuses the login.
  Future<Account> addAccount(AccountCreate account);

  /// The server's client at Google, or null when it has none and Gmail needs
  /// an app password.
  Future<String?> googleClientId();

  /// Adds the Gmail account that [code] from Google's sign-in is for. One that is
  /// there already keeps its mail and signs in with Google from now on. Throws
  /// [MailRefused] when Google refuses.
  Future<Account> addGoogleAccount(String code, {String? displayName});

  /// Whether Google shares the person's contacts with home. Null when the
  /// server is too old to say.
  Future<bool?> sharesGoogleContacts();
  Future<void> removeAccount(String accountId);

  /// Sets the name and the signature for mail from an account.
  Future<Account> saveSender(String accountId, {required String name, required String signature});

  /// Sends home a file to attach to a mail being written, and gives the id that
  /// [Outgoing.uploads] names it by. Home keeps it for 24 hours.
  Future<String> upload(String filename, Uint8List bytes);

  /// Saves to the account's Drafts folder; pass [draftId] to replace one.
  Future<Draft> saveDraft(Outgoing outgoing, {String? draftId});
  Future<void> deleteDraft(String draftId);

  /// Only a person's tap calls this; Kevin never sends. Returns the new
  /// message id. Throws [MailRefused] when the provider refuses it.
  Future<String> send(Outgoing outgoing);

  /// Sends [outgoing] after the seconds in which the person can take it back.
  /// Null from an older server, which has sent it at once.
  Future<OutboxMail?> sendSoon(Outgoing outgoing);

  /// Sends [outgoing] at [time]. Throws [MailRefused] on an older server.
  Future<OutboxMail> sendLater(Outgoing outgoing, DateTime time);

  /// Gives a message that waits another time.
  Future<OutboxMail> reschedule(String outboxId, DateTime time);

  /// What still has to be sent, the next to go first. Empty from an older server.
  Future<List<OutboxMail>> outbox();

  /// Takes a message back before it goes out. Gives the draft it is now.
  /// Throws [MailRefused] when it is too late.
  Future<TakenBack> takeBack(String outboxId);

  /// Sends a message that waits, or that failed, now.
  Future<void> sendNow(String outboxId);

  Future<SearchPage> search(
    String q, {
    String? account,
    String? from,
    DateTime? after,
    DateTime? before,
    bool? hasAttachment,
    String? label,
    String? cursor,
  });

  /// The people the person has written to, the most recent first, then their
  /// Google contacts if they allowed those.
  Future<List<Address>> contacts();

  /// Today's briefing, or null when none has been made yet (the 404).
  Future<Briefing?> briefing();

  /// Sent mail that nobody answered, newest first. Empty from an older server.
  Future<List<Nudge>> nudges();

  /// Takes a nudge away for good.
  Future<void> dismissNudge(String messageId);

  /// Ask your inbox. Throws [NotBuiltYet] on a server older than this.
  Future<AskAnswer> ask(String question, {String? account});

  /// Sends the app's own debug log (never mail) to the server, which asks
  /// Kevin what went wrong. [reason] is manual or crash.
  Future<DebugReport> sendDebugReport({
    required String reason,
    required String appVersion,
    required String platform,
    String? note,
    required List<String> lines,
  });

  /// The live connection. Reconnects by itself and passes Last-Event-ID.
  Stream<MailEvent> events();
}
