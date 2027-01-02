// The app's side of shared/api/openapi.yaml.
//
// SHARED CONTRACT. Change the OpenAPI file first, then these classes, then
// the example in shared/api/examples/ (test/contract_test.dart parses every
// example, and so does the server's test, so both sides agree on the JSON).
// Fields the screens don't use yet may be left out; a field that is here
// must match the schema.

DateTime _date(Object? v) => DateTime.parse(v as String);
List<T> _list<T>(Object? v, T Function(Map<String, dynamic>) f) =>
    ((v as List?) ?? const []).cast<Map<String, dynamic>>().map(f).toList();
List<String> _strings(Object? v) => ((v as List?) ?? const []).cast<String>();

class Address {
  const Address({required this.email, this.name = ''});
  final String email;
  final String name;

  /// What a person reads: the name, or the address when there is none.
  String get shown => name.isEmpty ? email : name;

  factory Address.fromJson(Map<String, dynamic> j) =>
      Address(email: j['email'] as String, name: (j['name'] as String?) ?? '');
  Map<String, dynamic> toJson() => {'email': email, if (name.isNotEmpty) 'name': name};
}

enum Verdict { checking, ok, spam, phishing, safe, none }

class KevinMark {
  const KevinMark({required this.verdict, this.reason = '', this.signals = const []});
  final Verdict verdict;
  final String reason;
  final List<String> signals;

  factory KevinMark.fromJson(Map<String, dynamic> j) => KevinMark(
        // A verdict added later reads as none, so an older app still loads.
        verdict: Verdict.values.asNameMap()[j['verdict']] ?? Verdict.none,
        reason: (j['reason'] as String?) ?? '',
        signals: _strings(j['signals']),
      );
}

enum Priority { needsYou, canWait }

class Triage {
  const Triage({required this.priority, this.why = '', this.todo});
  final Priority priority;
  final String why;
  final String? todo;

  factory Triage.fromJson(Map<String, dynamic> j) => Triage(
        priority: j['priority'] == 'needs_you' ? Priority.needsYou : Priority.canWait,
        why: (j['why'] as String?) ?? '',
        todo: j['todo'] as String?,
      );
}

class QuickAction {
  const QuickAction({required this.kind, required this.label, this.url});
  final String kind; // unsubscribe | track_package
  final String label;
  final String? url;

  factory QuickAction.fromJson(Map<String, dynamic> j) => QuickAction(
        kind: j['kind'] as String,
        label: j['label'] as String,
        url: j['url'] as String?,
      );
}

class ThreadSummary {
  const ThreadSummary({
    required this.id,
    required this.accountId,
    required this.subject,
    required this.participants,
    required this.snippet,
    required this.lastDate,
    required this.unread,
    required this.starred,
    required this.messageCount,
    required this.labels,
    required this.kevin,
    this.hasAttachment = false,
    this.triage,
    this.quickAction,
    this.recipients,
    this.snoozedUntil,
    this.muted,
  });
  final String id, accountId, subject, snippet;
  final List<Address> participants;

  /// Who the person's own mail goes to. Only set in Sent and Drafts.
  final List<Address>? recipients;
  final DateTime lastDate;
  final bool unread, starred, hasAttachment;
  final int messageCount;
  final List<String> labels;
  final KevinMark kevin;
  final Triage? triage;
  final QuickAction? quickAction;

  /// When it comes back to the inbox. Null when it isn't snoozed.
  final DateTime? snoozedUntil;

  /// New answers skip the inbox. Null from a server that can't mute.
  final bool? muted;

  factory ThreadSummary.fromJson(Map<String, dynamic> j) => ThreadSummary(
        id: j['id'] as String,
        accountId: j['account_id'] as String,
        subject: j['subject'] as String,
        participants: _list(j['participants'], Address.fromJson),
        snippet: j['snippet'] as String,
        lastDate: _date(j['last_date']),
        unread: j['unread'] as bool,
        starred: j['starred'] as bool,
        hasAttachment: (j['has_attachment'] as bool?) ?? false,
        messageCount: j['message_count'] as int,
        labels: _strings(j['labels']),
        kevin: KevinMark.fromJson(j['kevin'] as Map<String, dynamic>),
        triage: j['triage'] == null ? null : Triage.fromJson(j['triage'] as Map<String, dynamic>),
        quickAction: j['quick_action'] == null
            ? null
            : QuickAction.fromJson(j['quick_action'] as Map<String, dynamic>),
        recipients: j['recipients'] == null ? null : _list(j['recipients'], Address.fromJson),
        snoozedUntil: j['snoozed_until'] == null ? null : _date(j['snoozed_until']),
        muted: j['muted'] as bool?,
      );
}

class ThreadPage {
  const ThreadPage({required this.threads, this.nextCursor});
  final List<ThreadSummary> threads;
  final String? nextCursor;

  factory ThreadPage.fromJson(Map<String, dynamic> j) => ThreadPage(
        threads: _list(j['threads'], ThreadSummary.fromJson),
        nextCursor: j['next_cursor'] as String?,
      );
}

class Link {
  const Link({required this.text, required this.href, required this.mismatch, this.host});
  final String text, href;
  final String? host;
  final bool mismatch;

  factory Link.fromJson(Map<String, dynamic> j) => Link(
        text: j['text'] as String,
        href: j['href'] as String,
        host: j['host'] as String?,
        mismatch: j['mismatch'] as bool,
      );
}

class Attachment {
  const Attachment({required this.id, required this.filename, required this.contentType, required this.size});
  final String id, filename, contentType;
  final int size;

  factory Attachment.fromJson(Map<String, dynamic> j) => Attachment(
        id: j['id'] as String,
        filename: j['filename'] as String,
        contentType: j['content_type'] as String,
        size: j['size'] as int,
      );

  /// It may hold an invitation.
  bool get isCalendarFile =>
      contentType == 'text/calendar' ||
      contentType == 'application/ics' ||
      filename.toLowerCase().endsWith('.ics');
}

/// Someone who is invited, with their answer: needs_action, accepted,
/// tentative or declined.
class InvitedGuest {
  const InvitedGuest({required this.address, this.answer = 'needs_action', this.note = ''});
  final Address address;
  final String answer, note;

  factory InvitedGuest.fromJson(Map<String, dynamic> j) => InvitedGuest(
        address: _calendarPerson(j),
        answer: (j['answer'] as String?) ?? 'needs_action',
        note: (j['note'] as String?) ?? '',
      );
}

/// What an invitation in a message says.
class Invitation {
  const Invitation({
    required this.method,
    required this.title,
    required this.start,
    required this.end,
    this.location = '',
    this.allDay = false,
    this.timeZone,
    this.isRepeating = false,
    this.organizer,
    this.guests = const [],
    this.myAnswer,
    this.isOutdated = false,
  });

  /// REQUEST, CANCEL, REPLY or COUNTER.
  final String method;
  final String title, location;
  final bool allDay, isRepeating;

  /// 2027-01-08T19:00, a clock time in [timeZone], or 2027-01-08 for whole
  /// days. Then [end] is the day after the last one.
  final String start, end;
  final String? timeZone;
  final Address? organizer;
  final List<InvitedGuest> guests;
  final String? myAnswer;

  /// A newer message about the event came since.
  final bool isOutdated;

  factory Invitation.fromJson(Map<String, dynamic> j) {
    final organizer = j['organizer'] as Map<String, dynamic>?;
    return Invitation(
      method: j['method'] as String,
      title: j['title'] as String,
      location: j['location'] as String,
      allDay: j['all_day'] as bool,
      start: j['start'] as String,
      end: j['end'] as String,
      timeZone: j['time_zone'] as String?,
      isRepeating: j['rrule'] != null,
      organizer: organizer == null ? null : _calendarPerson(organizer),
      guests: _list(j['guests'], InvitedGuest.fromJson),
      myAnswer: j['my_answer'] as String?,
      isOutdated: j['is_outdated'] as bool,
    );
  }

  Invitation withMyAnswer(String answer) => Invitation(
        method: method,
        title: title,
        location: location,
        allDay: allDay,
        start: start,
        end: end,
        timeZone: timeZone,
        isRepeating: isRepeating,
        organizer: organizer,
        guests: guests,
        myAnswer: answer,
        isOutdated: isOutdated,
      );
}

/// A person as Kevin Calendar writes them.
Address _calendarPerson(Map<String, dynamic> j) =>
    Address(email: j['address'] as String, name: (j['name'] as String?) ?? '');

class Message {
  const Message({
    required this.id,
    required this.threadId,
    required this.accountId,
    required this.from,
    required this.to,
    required this.cc,
    required this.date,
    required this.subject,
    required this.bodyText,
    required this.links,
    required this.attachments,
    required this.seen,
    required this.starred,
    required this.labels,
    required this.kevin,
    this.bcc = const [],
    this.bodyHtml,
    this.remoteImages = 0,
    this.showImages = false,
    this.senderVerified = false,
    this.draft,
    this.senderBlocked = false,
  });
  final String id, threadId, accountId, subject, bodyText;
  final Address from;
  final List<Address> to, cc;

  /// Only on the person's own drafts and sent mail.
  final List<Address> bcc;
  final DateTime date;
  /// Sanitized HTML. Render it only with scripts off: on the web, a sandboxed
  /// iframe without allow-scripts, with the CSP
  /// "default-src 'none'; style-src 'unsafe-inline'; img-src data:"; on
  /// Android, JavaScript off and no network. See body_html in openapi.yaml
  /// and lib/ui/mail_html.dart.
  final String? bodyHtml;
  final int remoteImages;

  /// Load the remote pictures without asking: the person chose to always
  /// show this sender's pictures. The server never sets it for spam.
  final bool showImages;
  final List<Link> links;
  final List<Attachment> attachments;
  final bool seen, starred, senderVerified;

  /// The person blocks this sender. An older server doesn't say.
  final bool senderBlocked;
  final List<String> labels;
  final KevinMark kevin;

  /// Only on a draft that this app or another wrote with formatting.
  final DraftText? draft;

  factory Message.fromJson(Map<String, dynamic> j) => Message(
        id: j['id'] as String,
        threadId: j['thread_id'] as String,
        accountId: j['account_id'] as String,
        from: Address.fromJson(j['from'] as Map<String, dynamic>),
        to: _list(j['to'], Address.fromJson),
        cc: _list(j['cc'], Address.fromJson),
        bcc: _list(j['bcc'], Address.fromJson),
        date: _date(j['date']),
        subject: j['subject'] as String,
        bodyText: j['body_text'] as String,
        bodyHtml: j['body_html'] as String?,
        remoteImages: (j['remote_images'] as int?) ?? 0,
        showImages: (j['show_images'] as bool?) ?? false,
        links: _list(j['links'], Link.fromJson),
        attachments: _list(j['attachments'], Attachment.fromJson),
        seen: j['seen'] as bool,
        starred: j['starred'] as bool,
        labels: _strings(j['labels']),
        kevin: KevinMark.fromJson(j['kevin'] as Map<String, dynamic>),
        senderVerified: (j['sender_verified'] as bool?) ?? false,
        draft: j['draft'] == null ? null : DraftText.fromJson(j['draft'] as Map<String, dynamic>),
        senderBlocked: (j['sender_blocked'] as bool?) ?? false,
      );
}

/// A sender whose new mail goes to Kevin/Spam.
class BlockedSender {
  const BlockedSender({required this.email, required this.blockedAt});
  final String email;
  final DateTime blockedAt;

  factory BlockedSender.fromJson(Map<String, dynamic> j) =>
      BlockedSender(email: j['email'] as String, blockedAt: _date(j['blocked_at']));
}

/// A sender of newsletters or other list mail to one of the person's accounts.
class Subscription {
  const Subscription({
    required this.accountId,
    required this.sender,
    required this.recentCount,
    required this.lastDate,
    this.isBlocked = false,
    this.unsubscribedAt,
  });
  final String accountId;
  final Address sender;

  /// How many emails came in the last [SubscriptionList.days] days.
  final int recentCount;
  final DateTime lastDate;
  final bool isBlocked;

  /// When the sender was asked to stop. Null when it wasn't.
  final DateTime? unsubscribedAt;

  factory Subscription.fromJson(Map<String, dynamic> j) => Subscription(
        accountId: j['account_id'] as String,
        sender: Address.fromJson(j['sender'] as Map<String, dynamic>),
        recentCount: j['recent_count'] as int,
        lastDate: _date(j['last_date']),
        isBlocked: j['blocked'] as bool,
        unsubscribedAt: j['unsubscribed_at'] == null ? null : _date(j['unsubscribed_at']),
      );
}

/// The subscriptions, the most frequent sender first.
class SubscriptionList {
  const SubscriptionList({required this.subscriptions, required this.days});
  final List<Subscription> subscriptions;
  final int days;

  factory SubscriptionList.fromJson(Map<String, dynamic> j) => SubscriptionList(
        subscriptions: _list(j['subscriptions'], Subscription.fromJson),
        days: j['days'] as int,
      );
}

/// One picture of a message, fetched by the home server.
class MailImage {
  const MailImage({required this.contentType, required this.base64Data});
  final String contentType;
  final String base64Data;

  factory MailImage.fromJson(Map<String, dynamic> j) =>
      MailImage(contentType: j['content_type'] as String, base64Data: j['data'] as String);

  /// The picture as a data: URL, the only kind the mail view may load.
  String get dataUrl => 'data:$contentType;base64,$base64Data';
}

/// Kevin's words (summaries, replies, drafts, answers) and mail text are
/// shown as plain text only: never as HTML, Markdown or tappable links.
class KevinSummary {
  const KevinSummary({required this.points, required this.messageCount, required this.madeAt, this.asksYou});
  final List<String> points;
  final String? asksYou;
  final int messageCount;
  final DateTime madeAt;

  factory KevinSummary.fromJson(Map<String, dynamic> j) => KevinSummary(
        points: _strings(j['points']),
        asksYou: j['asks_you'] as String?,
        messageCount: j['message_count'] as int,
        madeAt: _date(j['made_at']),
      );
}

/// A flight, stay, table or ticket in a thread.
class Booking {
  const Booking({
    required this.title,
    required this.allDay,
    required this.start,
    this.end,
    this.timeZone,
    this.endTimeZone,
    this.location = '',
    this.notes = '',
    this.byKevin = false,
  });
  final String title, location, notes;
  final bool allDay;

  /// As the server writes them: 2027-03-04T20:15, a clock time in [timeZone]
  /// and [endTimeZone], or 2027-03-04 for whole days. Then [end] is the day
  /// after the last one.
  final String start;
  final String? end;
  final String? timeZone, endTimeZone;

  /// Kevin read it in the mail's words, so it can be wrong.
  final bool byKevin;

  factory Booking.fromJson(Map<String, dynamic> j) => Booking(
        title: j['title'] as String,
        allDay: j['all_day'] as bool,
        start: j['start'] as String,
        end: j['end'] as String?,
        timeZone: j['time_zone'] as String?,
        endTimeZone: j['end_time_zone'] as String?,
        location: j['location'] as String,
        notes: j['notes'] as String,
        byKevin: j['by_kevin'] as bool,
      );
}

/// The bookings of a thread, and where Kevin Calendar is. Without a calendar
/// at home there are none.
class BookingList {
  const BookingList({this.calendarAddress, this.bookings = const []});
  final Uri? calendarAddress;
  final List<Booking> bookings;

  factory BookingList.fromJson(Map<String, dynamic> j) {
    final address = j['calendar_address'] as String?;
    return BookingList(
      calendarAddress: address == null ? null : Uri.parse(address),
      bookings: [for (final booking in j['bookings'] as List) Booking.fromJson(booking as Map<String, dynamic>)],
    );
  }
}

/// One of the person's own labels. Gmail knows it by its name.
class MailLabel {
  const MailLabel({required this.accountId, required this.name});
  final String accountId, name;

  @override
  bool operator ==(Object other) => other is MailLabel && other.accountId == accountId && other.name == name;

  @override
  int get hashCode => Object.hash(accountId, name);
}

class Thread {
  const Thread({
    required this.id,
    required this.accountId,
    required this.subject,
    required this.labels,
    required this.messages,
    this.summary,
    this.canMakeTask = false,
    this.snoozedUntil,
    this.muted,
  });
  final String id, accountId, subject;
  final List<String> labels;
  final List<Message> messages;

  /// Whether home has Kevin Tasks. An older server doesn't say.
  final bool canMakeTask;
  final KevinSummary? summary;

  /// When it comes back to the inbox. Null when it isn't snoozed.
  final DateTime? snoozedUntil;

  /// New answers skip the inbox. Null from a server that can't mute.
  final bool? muted;

  factory Thread.fromJson(Map<String, dynamic> j) => Thread(
        id: j['id'] as String,
        accountId: j['account_id'] as String,
        subject: j['subject'] as String,
        labels: _strings(j['labels']),
        messages: _list(j['messages'], Message.fromJson),
        canMakeTask: j['can_make_task'] as bool? ?? false,
        snoozedUntil: j['snoozed_until'] == null ? null : _date(j['snoozed_until']),
        muted: j['muted'] as bool?,
        summary: j['summary'] == null
            ? null
            : KevinSummary.fromJson(j['summary'] as Map<String, dynamic>),
      );
}

/// How readily Kevin calls mail spam, and how readily phishing.
const filterLevels = ['off', 'relaxed', 'normal', 'strict'];

/// For how many seconds a sent message can be taken back, as in Gmail.
const undoSendChoices = [5, 10, 20, 30];

/// What a swipe over an email in a list does.
enum Swipe {
  archive('archive'),
  delete('delete'),
  readUnread('read_unread'),
  move('move'),
  snooze('snooze'),
  none('none');

  const Swipe(this.apiName);
  final String apiName;

  /// Null from a server that has no choice yet.
  static Swipe? fromApi(Object? name) => values.where((swipe) => swipe.apiName == name).firstOrNull;
}

class Settings {
  const Settings({
    required this.backgroundReading,
    required this.spamLevel,
    this.phishingLevel = 'normal',
    required this.briefing,
    required this.briefingTime,
    required this.theme,
    this.nudges,
    this.undoSendSeconds,
    this.swipeLeft,
    this.swipeRight,
    this.keyboardShortcuts,
  });
  final bool backgroundReading, briefing;

  /// Point out sent mail that nobody answered. Null from a server that can't.
  final bool? nudges;

  /// How long a sent message can be taken back. Null from a server that can't.
  final int? undoSendSeconds;

  /// Null from a server that can't keep them: then a swipe archives.
  final Swipe? swipeLeft, swipeRight;

  /// Null from a server that can't keep it: then there are no shortcuts.
  final bool? keyboardShortcuts;
  final String spamLevel, phishingLevel; // off | relaxed | normal | strict
  final String briefingTime; // "08:00"
  final String theme; // system | light | dark

  factory Settings.fromJson(Map<String, dynamic> j) => Settings(
        backgroundReading: j['background_reading'] as bool,
        spamLevel: _spamLevelFromJson(j),
        phishingLevel: _phishingLevelFromJson(j),
        briefing: j['briefing'] as bool,
        briefingTime: j['briefing_time'] as String,
        theme: j['theme'] as String,
        nudges: j['nudges'] as bool?,
        undoSendSeconds: j['undo_send_s'] as int?,
        swipeLeft: Swipe.fromApi(j['swipe_left']),
        swipeRight: Swipe.fromApi(j['swipe_right']),
        keyboardShortcuts: j['keyboard_shortcuts'] as bool?,
      );

  /// A server older than spam levels sends only the on/off switch.
  static String _spamLevelFromJson(Map<String, dynamic> j) {
    final level = j['spam_level'];
    if (level is String && filterLevels.contains(level)) return level;
    final switchedOn = j['spam_protection'] as bool? ?? true;
    return switchedOn ? 'normal' : 'off';
  }

  /// A server older than phishing levels sends none, and checks as normal.
  static String _phishingLevelFromJson(Map<String, dynamic> j) {
    final level = j['phishing_level'];
    if (level is String && filterLevels.contains(level)) return level;
    return 'normal';
  }

  Map<String, dynamic> toJson() => {
        'background_reading': backgroundReading,
        'spam_level': spamLevel,
        'phishing_level': phishingLevel,
        // An older server reads only this switch.
        'spam_protection': spamLevel != 'off',
        'briefing': briefing,
        'briefing_time': briefingTime,
        'theme': theme,
        'nudges': ?nudges,
        'undo_send_s': ?undoSendSeconds,
        'swipe_left': ?swipeLeft?.apiName,
        'swipe_right': ?swipeRight?.apiName,
        'keyboard_shortcuts': ?keyboardShortcuts,
      };
}

class Connection {
  const Connection({required this.tlsGroup, required this.postQuantum, required this.via});
  final String tlsGroup;
  final bool postQuantum;
  final String via; // home | vpn

  factory Connection.fromJson(Map<String, dynamic> j) => Connection(
        tlsGroup: j['tls_group'] as String,
        postQuantum: j['post_quantum'] as bool,
        via: j['via'] as String,
      );
}

/// Whether Kevin remembers things from the person's mail.
class EmailTask {
  const EmailTask({required this.id, required this.title, required this.isNew});
  final String id, title;

  /// False for one that was there already.
  final bool isNew;

  factory EmailTask.fromJson(Map<String, dynamic> json) =>
      EmailTask(id: json['id'] as String, title: json['title'] as String, isNew: json['is_new'] as bool);
}

class KevinMemory {
  const KevinMemory({required this.isAvailable, required this.isOn});

  /// False for a home server that can't do it. Then there is no switch.
  final bool isAvailable;
  final bool isOn;

  factory KevinMemory.fromJson(Map<String, dynamic> json) =>
      KevinMemory(isAvailable: json['available'] as bool, isOn: json['on'] as bool);
}

/// One server-sent event. Ids and marks only; the app refetches what changed.
class MailEvent {
  const MailEvent({required this.id, required this.type, required this.at, this.accountId, this.threadId, this.messageId, this.mark});
  final String id, type;
  final DateTime at;
  final String? accountId, threadId, messageId;
  final KevinMark? mark;

  factory MailEvent.fromJson(Map<String, dynamic> j) => MailEvent(
        id: j['id'] as String,
        type: j['type'] as String,
        at: _date(j['at']),
        accountId: j['account_id'] as String?,
        threadId: j['thread_id'] as String?,
        messageId: j['message_id'] as String?,
        mark: j['mark'] == null ? null : KevinMark.fromJson(j['mark'] as Map<String, dynamic>),
      );
}

// Added for the screens: accounts, drafts and sending, search, the
// briefing, proofread fixes and Ask your inbox.

enum ProviderKind { gmail, imap, protonBridge }

/// Unknown kinds read as imap, so a newer server never breaks /v1/me.
ProviderKind _kind(Object? v) => v == 'proton_bridge'
    ? ProviderKind.protonBridge
    : ProviderKind.values.asNameMap()[v] ?? ProviderKind.imap;
String _kindJson(ProviderKind k) => k == ProviderKind.protonBridge ? 'proton_bridge' : k.name;

enum AccountStatus { syncing, connected, loginFailed, offline }

class Account {
  const Account({
    required this.id,
    required this.kind,
    required this.email,
    required this.displayName,
    required this.status,
    this.lastSync,
    this.providerTlsGroup,
    this.senderName,
    this.signature,
  });
  final String id, email, displayName;
  final ProviderKind kind;
  final AccountStatus status;
  final DateTime? lastSync;
  final String? providerTlsGroup;

  /// The name on mail from this account, and the text under a new email. Null
  /// from a server that has neither, and no formatting.
  final String? senderName, signature;

  factory Account.fromJson(Map<String, dynamic> j) => Account(
        id: j['id'] as String,
        kind: _kind(j['kind']),
        email: j['email'] as String,
        displayName: j['display_name'] as String,
        // Unknown statuses read as offline, so a newer server never breaks /v1/me.
        status: j['status'] == 'login_failed'
            ? AccountStatus.loginFailed
            : AccountStatus.values.asNameMap()[j['status']] ?? AccountStatus.offline,
        lastSync: j['last_sync'] == null ? null : _date(j['last_sync']),
        providerTlsGroup: j['provider_tls_group'] as String?,
        senderName: j['sender_name'] as String?,
        signature: j['signature'] as String?,
      );
}

class Me {
  const Me({required this.userId, required this.name, required this.accounts});
  final String userId, name;
  final List<Account> accounts;

  factory Me.fromJson(Map<String, dynamic> j) {
    final user = j['user'] as Map<String, dynamic>;
    return Me(
      userId: user['id'] as String,
      name: user['name'] as String,
      accounts: _list(j['accounts'], Account.fromJson),
    );
  }
}

/// A new mail account. The password is an app password; it is sent once and
/// never comes back.
class AccountCreate {
  const AccountCreate({
    required this.kind,
    required this.email,
    required this.displayName,
    required this.username,
    required this.password,
    this.imapHost,
    this.imapPort = 993,
    this.smtpHost,
    this.smtpPort = 465,
  });
  final ProviderKind kind;
  final String email, displayName, username, password;
  final String? imapHost, smtpHost;
  final int imapPort, smtpPort;

  Map<String, dynamic> toJson() => {
        'kind': _kindJson(kind),
        'email': email,
        'display_name': displayName,
        'username': username,
        'password': password,
        if (imapHost != null) 'imap_host': imapHost,
        'imap_port': imapPort,
        if (smtpHost != null) 'smtp_host': smtpHost,
        'smtp_port': smtpPort,
      };
}

/// A message being written: what the API calls Outgoing.
enum TextMark { bold, italic, underline, strikethrough }

/// A styled part of a text. [start] and [end] count characters as the server
/// does, so an emoji is one.
class TextFormat {
  const TextFormat({required this.start, required this.end, required this.mark});
  final int start, end;
  final TextMark mark;

  factory TextFormat.fromJson(Map<String, dynamic> j) => TextFormat(
        start: j['start'] as int,
        end: j['end'] as int,
        mark: TextMark.values.byName(j['style'] as String),
      );
  Map<String, dynamic> toJson() => {'start': start, 'end': end, 'style': mark.name};
}

/// What a saved draft goes on with.
class DraftText {
  const DraftText({required this.bodyText, this.formats = const [], this.quotedText = ''});
  final String bodyText;
  final List<TextFormat> formats;

  /// The message quoted under it. Empty when there is none.
  final String quotedText;

  factory DraftText.fromJson(Map<String, dynamic> j) => DraftText(
        bodyText: j['body_text'] as String,
        formats: _list(j['formats'], TextFormat.fromJson),
        quotedText: (j['quoted_text'] as String?) ?? '',
      );
}

/// The message that the end of a body quotes, from character [start] on.
class Quote {
  const Quote({required this.messageId, required this.start});
  final String messageId;
  final int start;

  factory Quote.fromJson(Map<String, dynamic> j) =>
      Quote(messageId: j['message_id'] as String, start: j['start'] as int);
  Map<String, dynamic> toJson() => {'message_id': messageId, 'start': start};
}

class Outgoing {
  const Outgoing({
    required this.accountId,
    required this.to,
    required this.subject,
    required this.bodyText,
    this.cc = const [],
    this.bcc = const [],
    this.inReplyTo,
    this.forwardOf,
    this.uploads = const [],
    this.draftId,
    this.formats,
    this.quote,
  });
  final String accountId, subject, bodyText;

  /// Null sends plain text only.
  final List<TextFormat>? formats;
  final Quote? quote;
  final List<Address> to, cc, bcc;
  final String? inReplyTo, forwardOf, draftId;
  final List<String> uploads;

  factory Outgoing.fromJson(Map<String, dynamic> j) => Outgoing(
        accountId: j['account_id'] as String,
        to: _list(j['to'], Address.fromJson),
        cc: _list(j['cc'], Address.fromJson),
        bcc: _list(j['bcc'], Address.fromJson),
        subject: j['subject'] as String,
        bodyText: j['body_text'] as String,
        inReplyTo: j['in_reply_to'] as String?,
        forwardOf: j['forward_of'] as String?,
        uploads: _strings(j['uploads']),
        draftId: j['draft_id'] as String?,
        formats: j['formats'] == null ? null : _list(j['formats'], TextFormat.fromJson),
        quote: j['quote'] == null ? null : Quote.fromJson(j['quote'] as Map<String, dynamic>),
      );
  Map<String, dynamic> toJson() => {
        'account_id': accountId,
        'to': [for (final a in to) a.toJson()],
        if (cc.isNotEmpty) 'cc': [for (final a in cc) a.toJson()],
        if (bcc.isNotEmpty) 'bcc': [for (final a in bcc) a.toJson()],
        'subject': subject,
        'body_text': bodyText,
        if (inReplyTo != null) 'in_reply_to': inReplyTo,
        if (forwardOf != null) 'forward_of': forwardOf,
        if (uploads.isNotEmpty) 'uploads': uploads,
        if (draftId != null) 'draft_id': draftId,
        if (formats != null) 'formats': [for (final format in formats!) format.toJson()],
        'quote': ?quote?.toJson(),
      };
}

/// How a message that is still to be sent is doing.
enum OutboxState { waiting, sending, cancelling, failed, unclear, sent, cancelled }

/// A message the home server sends in a moment, or at a chosen time.
class OutboxMail {
  const OutboxMail({
    required this.id,
    required this.accountId,
    required this.state,
    required this.sendAt,
    required this.secondsLeft,
    required this.isScheduled,
    required this.to,
    required this.subject,
    required this.snippet,
    this.problem = '',
  });
  final String id, accountId, subject, snippet;
  final OutboxState state;
  final DateTime sendAt;

  /// For how many seconds, from when home said so, Undo still works.
  final int secondsLeft;

  /// The person chose the time.
  final bool isScheduled;
  final List<Address> to;

  /// Why it is not sent yet, in words for the person.
  final String problem;

  /// The person should know: it did not go out as it should have.
  bool get needsAttention => state == OutboxState.failed || state == OutboxState.unclear || problem.isNotEmpty;

  factory OutboxMail.fromJson(Map<String, dynamic> j) => OutboxMail(
        id: j['id'] as String,
        accountId: j['account_id'] as String,
        // A state from a newer server is one this app has nothing to say about.
        state: OutboxState.values.asNameMap()[j['state']] ?? OutboxState.sending,
        sendAt: _date(j['send_at']),
        secondsLeft: j['seconds_left'] as int,
        isScheduled: j['scheduled'] as bool,
        to: _list(j['to'], Address.fromJson),
        subject: j['subject'] as String,
        snippet: j['snippet'] as String,
        problem: (j['problem'] as String?) ?? '',
      );
}

class Draft {
  const Draft({required this.id, required this.outgoing, required this.savedAt});
  final String id;
  final Outgoing outgoing;
  final DateTime savedAt;

  factory Draft.fromJson(Map<String, dynamic> j) => Draft(
        id: j['id'] as String,
        outgoing: Outgoing.fromJson(j['outgoing'] as Map<String, dynamic>),
        savedAt: _date(j['saved_at']),
      );
}

class MessageRef {
  const MessageRef({required this.messageId, required this.threadId, required this.subject, required this.from, required this.date});
  final String messageId, threadId, subject;
  final Address from;
  final DateTime date;

  factory MessageRef.fromJson(Map<String, dynamic> j) => MessageRef(
        messageId: j['message_id'] as String,
        threadId: j['thread_id'] as String,
        subject: j['subject'] as String,
        from: Address.fromJson(j['from'] as Map<String, dynamic>),
        date: _date(j['date']),
      );
}

class SearchHit {
  const SearchHit({required this.ref, required this.snippet, this.highlights = const []});
  final MessageRef ref;
  final String snippet;

  /// [start, end) character ranges in [snippet] to bold.
  final List<(int, int)> highlights;

  factory SearchHit.fromJson(Map<String, dynamic> j) => SearchHit(
        ref: MessageRef.fromJson(j['ref'] as Map<String, dynamic>),
        snippet: j['snippet'] as String,
        highlights: [
          for (final r in (j['highlights'] as List?) ?? const [])
            ((r as List)[0] as int, r[1] as int),
        ],
      );
}

class SearchPage {
  const SearchPage({required this.hits, this.nextCursor});
  final List<SearchHit> hits;
  final String? nextCursor;

  factory SearchPage.fromJson(Map<String, dynamic> j) => SearchPage(
        hits: _list(j['hits'], SearchHit.fromJson),
        nextCursor: j['next_cursor'] as String?,
      );
}

class Briefing {
  const Briefing({required this.madeAt, required this.text, required this.needsYou, required this.canWait, required this.spam});
  final DateTime madeAt;
  final String text;
  final int needsYou, canWait, spam;

  factory Briefing.fromJson(Map<String, dynamic> j) => Briefing(
        madeAt: _date(j['made_at']),
        text: j['text'] as String,
        needsYou: j['needs_you'] as int,
        canWait: j['can_wait'] as int,
        spam: j['spam'] as int,
      );
}

/// Mail the person sent that nobody answered, with Kevin's follow-up.
class Nudge {
  const Nudge({
    required this.messageId,
    required this.threadId,
    required this.subject,
    required this.to,
    required this.sentAt,
    required this.why,
    required this.text,
  });
  final String messageId, threadId, subject, why, text;
  final List<Address> to;
  final DateTime sentAt;

  factory Nudge.fromJson(Map<String, dynamic> j) => Nudge(
        messageId: j['message_id'] as String,
        threadId: j['thread_id'] as String,
        subject: j['subject'] as String,
        to: [for (final person in j['to'] as List) Address.fromJson(person as Map<String, dynamic>)],
        sentAt: _date(j['sent_at']),
        why: j['why'] as String,
        text: j['text'] as String,
      );
}

/// One proofread fix: replace text[start, end) with [replacement].
class Fix {
  const Fix({required this.start, required this.end, required this.original, required this.replacement, this.why});
  final int start, end;
  final String original, replacement;
  final String? why;

  factory Fix.fromJson(Map<String, dynamic> j) => Fix(
        start: j['start'] as int,
        end: j['end'] as int,
        original: j['original'] as String,
        replacement: j['replacement'] as String,
        why: j['why'] as String?,
      );
}

/// A debug report as the server kept it, with Kevin's look at it.
class DebugReport {
  const DebugReport({required this.id, required this.reason, this.analysis, this.analysisError});
  final String id;

  /// manual or crash.
  final String reason;

  /// Kevin's few lines on what went wrong, when he could answer.
  final String? analysis;

  /// Why Kevin gave no answer. The report is kept either way.
  final String? analysisError;

  factory DebugReport.fromJson(Map<String, dynamic> j) => DebugReport(
        id: j['id'] as String,
        reason: j['reason'] as String,
        analysis: j['analysis'] as String?,
        analysisError: j['analysis_error'] as String?,
      );
}

class AskAnswer {
  const AskAnswer({required this.answer, required this.sources});
  final String answer;
  final List<MessageRef> sources;

  factory AskAnswer.fromJson(Map<String, dynamic> j) => AskAnswer(
        answer: j['answer'] as String,
        sources: _list(j['sources'], MessageRef.fromJson),
      );
}
