// A stand-in MailApi with the cabin-weekend mail from the UI designs.
// The widget tests use it, and so does the demo on the sign-in screen
// ("Try the demo"), which lets people and app store reviewers try the app
// without a server.
//
// It keeps state in memory: archive, trash, star, read, move and the spam
// verdicts change what the views return, so the screens can be tried end to
// end. Nothing is ever really sent.
import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'mail_api.dart';
import 'models.dart';

class FakeMailApi implements MailApi {
  FakeMailApi({this.kevinBusy = false, this.signedOut = false}) {
    for (final t in _seed()) {
      _threads[t.id] = t;
    }
  }

  /// Make every Kevin call fail, to test the "Kevin is busy" state.
  bool kevinBusy;

  /// What [bookings] finds, by thread id. The demo has no calendar to open.
  final foundBookings = <String, BookingList>{};

  /// What [invitation] finds, by message id. Tests fill it.
  final invitations = <String, Invitation>{};

  /// What [answerInvitation] was given, as "messageId/answer/note". Tests read it.
  final invitationAnswers = <String>[];

  /// Make every call fail with [SignInAgain], to test the sign-in screen.
  bool signedOut;

  /// What [send] was given, newest last. Tests read it.
  final sent = <Outgoing>[];

  /// Messages whose sender was set to always show pictures. Tests read it.
  final imageSenders = <String>{};

  /// Blocked addresses, and when. Tests read it.
  final blocked = <String, DateTime>{};

  /// Senders that were asked to stop, and when. Tests read it.
  final unsubscribed = <String, DateTime>{};

  /// Senders that want the person on their website, by address.
  final unsubscribePages = <String, String>{'orders@trailhead.example.com': 'https://trailhead.example.com/email'};

  /// What [messageImage] was asked for, as "messageId/index". Tests read it.
  final imagesAsked = <String>[];

  /// The server's client at Google. The demo has none.
  String? googleClient;

  /// Whether Google shares contacts. Null plays an older server.
  bool? googleContactsShared = false;

  /// The codes from Google that home was given. Tests read it.
  final googleCodes = <String>[];
  final drafts = <String, Draft>{};

  /// The tasks made from emails, by thread. Tests read it.
  final tasks = <String, EmailTask>{};

  /// The names of the files that were uploaded, by upload id. Tests read it.
  final uploads = <String, String>{};

  /// Sent mail that nobody answered. The demo has none; tests add some.
  final openNudges = <Nudge>[];

  /// The labels of the demo's Gmail account.
  final labelNames = <String>['Receipts', 'Trips'];

  final _events = StreamController<MailEvent>.broadcast();
  // Ids only go up, so a removed draft or account never frees an id that a
  // newer one still uses.
  var _nextDraft = 0;
  var _nextAccount = 1;
  var _nextScheduled = 0;
  var _nextTask = 0;
  final _threads = <String, ThreadSummary>{};
  final _accounts = <Account>[
    Account(
      id: 'a_gmail',
      kind: ProviderKind.gmail,
      email: 'alex@example.com',
      displayName: "Alex's Gmail",
      status: AccountStatus.connected,
      lastSync: DateTime.utc(2026, 12, 5, 15, 40),
      providerTlsGroup: 'X25519MLKEM768',
      senderName: 'Alex',
      signature: '',
    ),
  ];
  /// The demo has no home server, so no memory either. Tests change this.
  KevinMemory memory = const KevinMemory(isAvailable: false, isOn: false);

  Settings _settings = const Settings(
    backgroundReading: true,
    spamLevel: 'normal',
    briefing: true,
    briefingTime: '08:00',
    theme: 'system',
    nudges: true,
    undoSendSeconds: 5,
    swipeLeft: Swipe.archive,
    swipeRight: Swipe.archive,
    keyboardShortcuts: true,
  );

  static const me_ = Address(name: 'Alex', email: 'alex@example.com');
  static const dana = Address(name: 'Dana Whitfield', email: 'dana@example.com');
  static const sam = Address(name: 'Sam Okafor', email: 'sam@example.com');
  static const parcel = Address(name: 'Parcel Support', email: 'help@parcel-support.example.net');

  static ThreadSummary _t(
    String id,
    Address from,
    String subject,
    String snippet,
    DateTime at, {
    bool unread = true,
    int count = 1,
    List<String> labels = const ['INBOX'],
    KevinMark kevin = const KevinMark(verdict: Verdict.ok),
    Triage? triage,
    QuickAction? quickAction,
    bool hasAttachment = false,
  }) => ThreadSummary(
    muted: false,
    id: id,
    accountId: 'a_gmail',
    subject: subject,
    participants: [from],
    snippet: snippet,
    lastDate: at,
    unread: unread,
    starred: false,
    messageCount: count,
    labels: labels,
    kevin: kevin,
    triage: triage,
    quickAction: quickAction,
    hasAttachment: hasAttachment,
  );

  static List<ThreadSummary> _seed() => [
    _t(
      't_cabin',
      dana,
      "Re: Cabin weekend, who's bringing what",
      'That settles breakfast and drinks. Alex, could you take Saturday dinner?',
      DateTime.utc(2026, 12, 5, 15, 41),
      count: 6,
      triage: const Triage(priority: Priority.needsYou, why: 'Dana asked you a question'),
    ),
    _t(
      't_dental',
      const Address(name: 'Maple Street Dental', email: 'office@maplestreetdental.example.com'),
      'Please confirm your cleaning on Thursday',
      'Reply YES to confirm your appointment.',
      DateTime.utc(2026, 12, 5, 14, 15),
      triage: const Triage(
        priority: Priority.needsYou,
        why: 'Asks you to confirm',
        todo: 'To do: confirm by Wednesday',
      ),
    ),
    _t(
      't_water',
      const Address(name: 'City Water', email: 'billing@citywater.example.gov'),
      'Your December bill is ready',
      'Your bill of \$42.18 is due December 12.',
      DateTime.utc(2026, 12, 4, 16, 0),
      hasAttachment: true,
      triage: const Triage(priority: Priority.needsYou, why: 'A bill is due', todo: 'To do: pay by Dec 12'),
    ),
    _t(
      't_parcel',
      parcel,
      'Action needed: your delivery is on hold',
      'We tried to deliver your package but a customs fee is unpaid.',
      DateTime.utc(2026, 12, 5, 13, 2),
      kevin: const KevinMark(
        verdict: Verdict.phishing,
        reason: "It claims to be a delivery company, but the sender's address isn't theirs.",
        signals: ['dmarc_fail', 'link_mismatch', 'first_time_sender'],
      ),
      triage: const Triage(priority: Priority.needsYou, why: 'Possible phishing, links are off'),
    ),
    _t(
      't_trail',
      const Address(name: 'Trailhead Outfitters', email: 'orders@trailhead.example.com'),
      'Your order has shipped',
      'Your order is on its way.',
      DateTime.utc(2026, 12, 5, 12, 0),
      unread: false,
      triage: const Triage(priority: Priority.canWait),
      quickAction: const QuickAction(
        kind: 'track_package',
        label: 'Track package',
        url: 'https://track.example.com/1Z999',
      ),
    ),
    _t(
      't_loaf',
      const Address(name: 'The Weekly Loaf', email: 'news@weeklyloaf.example.com'),
      'Five sourdough mistakes to stop making',
      'This week: hydration, starters and patience.',
      DateTime.utc(2026, 12, 5, 11, 0),
      unread: false,
      triage: const Triage(priority: Priority.canWait),
      quickAction: const QuickAction(
        kind: 'unsubscribe',
        label: 'Unsubscribe',
        url: 'https://weeklyloaf.example.com/unsub',
      ),
    ),
    _t(
      't_prize',
      const Address(name: 'Prize Center', email: 'winner@prize-center.example.biz'),
      'You have been selected, claim your reward',
      'Claim your reward today.',
      DateTime.utc(2026, 12, 5, 16, 20),
      labels: const ['Kevin/Spam'],
      kevin: const KevinMark(
        verdict: Verdict.spam,
        reason: "A prize you never entered, from a sender you've never written to.",
      ),
    ),
    _t(
      't_seo',
      const Address(name: 'SEO Growth Team', email: 'growth@seo-team.example.org'),
      'Quick question about your website',
      'I noticed your website could rank higher.',
      DateTime.utc(2026, 12, 4, 10, 0),
      labels: const ['Kevin/Spam'],
      kevin: const KevinMark(verdict: Verdict.spam, reason: 'A cold sales pitch sent to many people at once.'),
    ),
  ];

  void _check() {
    if (signedOut) throw const SignInAgain();
  }

  Future<T> _kevin<T>(T value) async {
    _check();
    if (kevinBusy) throw const KevinBusy();
    return value;
  }

  bool _inView(ThreadSummary t, MailView view) {
    final spam = t.labels.contains('Kevin/Spam');
    final trash = t.labels.contains('TRASH');
    if (trash) return view == MailView.trash;
    return switch (view) {
      MailView.forYou => t.labels.contains('INBOX'),
      MailView.inbox => t.labels.contains('INBOX'),
      MailView.archived => _isArchived(t) && t.snoozedUntil == null,
      MailView.snoozed => t.snoozedUntil != null,
      MailView.all => !spam && !t.labels.contains('DRAFT'),
      MailView.unread => !spam && t.unread,
      MailView.starred => t.starred,
      MailView.sent => t.labels.contains('SENT'),
      MailView.drafts => t.labels.contains('DRAFT'),
      MailView.kevinSpam => spam,
      MailView.trash || MailView.scheduled => false,
    };
  }

  /// Out of the inbox, and not spam, a draft or only your own sent mail.
  bool _isArchived(ThreadSummary t) {
    const ownOrSpam = {'INBOX', 'Kevin/Spam', 'SENT', 'DRAFT'};
    return !t.labels.any(ownOrSpam.contains);
  }

  int _rank(ThreadSummary t) => t.triage?.priority == Priority.needsYou ? 0 : 1;

  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async {
    _check();
    final list = _threads.values.where((t) => _inView(t, view)).toList()
      ..sort(
        (a, b) =>
            view == MailView.forYou && _rank(a) != _rank(b) ? _rank(a) - _rank(b) : b.lastDate.compareTo(a.lastDate),
      );
    return ThreadPage(threads: list);
  }

  @override
  Future<Map<String, List<String>>> labels() async {
    _check();
    return {'a_gmail': [...labelNames]};
  }

  @override
  Future<ThreadPage> labelled(MailLabel label, {String? cursor}) async {
    _check();
    final list = _threads.values.where((t) => t.labels.contains(label.name) && !t.labels.contains('TRASH')).toList()
      ..sort((a, b) => b.lastDate.compareTo(a.lastDate));
    return ThreadPage(threads: list);
  }

  String _body(ThreadSummary s) => switch (s.id) {
    't_cabin' =>
      'That settles breakfast and drinks. Alex, could you take Saturday dinner? Your chili was a hit last year. '
          'And if you have firewood to spare, bring a few bundles, the cabin only supplies the first night.\n\n'
          'See you all on the 16th!\nDana',
    't_parcel' =>
      'We tried to deliver your package but a customs fee is unpaid. Pay within 24 hours or it will be returned to the sender.',
    _ => s.snippet,
  };

  List<Attachment> _files(ThreadSummary thread, String messageId) => [
    if (thread.hasAttachment)
      const Attachment(id: 'att1', filename: 'bill-december.pdf', contentType: 'application/pdf', size: 48213),
    if (invitations.containsKey(messageId))
      const Attachment(id: 'att2', filename: 'invite.ics', contentType: 'text/calendar', size: 1200),
  ];

  @override
  Future<Thread> thread(String threadId, {bool trash = false}) async {
    _check();
    final s = _threads[threadId];
    if (s == null) throw StateError('no thread $threadId');
    final draft = drafts.values.where((d) => 't_${d.id}' == threadId).firstOrNull;
    if (draft != null) return _draftThread(s, draft);
    final phishing = s.kevin.verdict == Verdict.phishing;
    Message msg(int i, Address from, String body, DateTime at) => Message(
      id: 'm_${s.id}_$i',
      threadId: s.id,
      accountId: s.accountId,
      from: from,
      to: [me_, if (s.id == 't_cabin') sam],
      cc: const [],
      date: at,
      subject: s.subject,
      bodyText: body,
      links: phishing
          ? const [
              Link(
                text: 'Pay the fee now',
                href: 'https://pay-fee.example.xyz/p',
                host: 'pay-fee.example.xyz',
                mismatch: true,
              ),
            ]
          : const [],
      attachments: _files(s, 'm_${s.id}_$i'),
      seen: !s.unread,
      starred: s.starred,
      labels: s.labels,
      kevin: s.kevin,
      remoteImages: phishing ? 2 : 0,
      senderVerified: !phishing,
      senderBlocked: blocked.containsKey(from.email),
    );
    final earlier = [
      for (var i = 1; i < s.messageCount; i++)
        msg(
          i,
          i.isOdd ? sam : dana,
          'Earlier message $i about the cabin.',
          s.lastDate.subtract(Duration(hours: (s.messageCount - i) * 5)),
        ),
    ];
    return Thread(
      id: s.id,
      accountId: s.accountId,
      subject: s.subject,
      labels: s.labels,
      messages: [...earlier, msg(s.messageCount, s.participants.first, _body(s), s.lastDate)],
      canMakeTask: true,
      snoozedUntil: s.snoozedUntil,
      muted: s.muted,
    );
  }

  /// As on the server, a draft's message id is the draft's id.
  static Thread _draftThread(ThreadSummary s, Draft draft) => Thread(
    id: s.id,
    accountId: s.accountId,
    subject: s.subject,
    labels: s.labels,
    messages: [
      Message(
        id: draft.id,
        threadId: s.id,
        accountId: s.accountId,
        from: me_,
        to: draft.outgoing.to,
        cc: draft.outgoing.cc,
        bcc: draft.outgoing.bcc,
        date: draft.savedAt,
        subject: draft.outgoing.subject,
        bodyText: draft.outgoing.bodyText,
        links: const [],
        attachments: const [],
        seen: true,
        starred: s.starred,
        labels: s.labels,
        kevin: s.kevin,
        draft: _draftText(draft.outgoing),
      ),
    ],
  );

  static DraftText? _draftText(Outgoing outgoing) {
    if (outgoing.formats == null) return null;
    final quoteStart = outgoing.quote?.start;
    if (quoteStart == null) return DraftText(bodyText: outgoing.bodyText, formats: outgoing.formats!);
    final characters = outgoing.bodyText.runes;
    return DraftText(
      bodyText: String.fromCharCodes(characters.take(quoteStart)).trimRight(),
      formats: outgoing.formats!,
      quotedText: String.fromCharCodes(characters.skip(quoteStart)),
    );
  }

  ThreadSummary _copy(
    ThreadSummary t, {
    bool? unread,
    bool? starred,
    List<String>? labels,
    KevinMark? kevin,
    DateTime? snoozedUntil,
    bool endsSnooze = false,
    bool? muted,
  }) =>
      ThreadSummary(
        id: t.id,
        accountId: t.accountId,
        subject: t.subject,
        participants: t.participants,
        snippet: t.snippet,
        lastDate: t.lastDate,
        unread: unread ?? t.unread,
        starred: starred ?? t.starred,
        messageCount: t.messageCount,
        labels: labels ?? t.labels,
        kevin: kevin ?? t.kevin,
        hasAttachment: t.hasAttachment,
        triage: t.triage,
        quickAction: t.quickAction,
        recipients: t.recipients,
        snoozedUntil: endsSnooze ? null : snoozedUntil ?? t.snoozedUntil,
        muted: muted ?? t.muted,
      );

  @override
  Future<String> threadOfMessage(String messageId) async {
    _check();
    final threadId = _threads.keys.where((id) => messageId.startsWith('m_${id}_')).firstOrNull;
    return threadId ?? (throw const MailRefused("That email isn't here any more."));
  }

  @override
  Future<EmailTask> makeTask(String threadId, {bool again = false}) async {
    _check();
    final known = tasks[threadId];
    if (known != null && !again) return EmailTask(id: known.id, title: known.title, isNew: false);
    final task = EmailTask(id: 'task_${_nextTask++}', title: _threads[threadId]!.subject, isNew: true);
    return tasks[threadId] = task;
  }

  @override
  Future<void> deleteTask(String taskId) async {
    _check();
    tasks.removeWhere((_, task) => task.id == taskId);
  }

  @override
  Future<ThreadSummary> act(String threadId, String action, {String? label, DateTime? until}) async {
    _check();
    final t = _threads[threadId];
    if (t == null) throw StateError('no thread $threadId');
    if (const {'move', 'add_label', 'remove_label'}.contains(action) && (label == null || label.isEmpty)) {
      throw ArgumentError.notNull('label');
    }
    final labels = [...t.labels];
    if (action == 'add_label' && !labelNames.contains(label)) labelNames.add(label!);
    final next = switch (action) {
      'snooze' => _copy(t, labels: labels..removeWhere(const {'INBOX', 'TRASH'}.contains), snoozedUntil: until),
      'archive' => _copy(t, labels: labels..removeWhere(const {'INBOX', 'TRASH'}.contains), endsSnooze: true),
      'mute' => _copy(t, labels: labels..removeWhere(const {'INBOX', 'TRASH'}.contains), endsSnooze: true, muted: true),
      'unmute' => _copy(t, muted: false),
      'trash' => _copy(t, endsSnooze: true, labels: [...labels.where((l) => l != 'INBOX'), 'TRASH']),
      'restore' => _copy(t, endsSnooze: true, labels: [...labels.where((l) => l != 'TRASH'), 'INBOX']),
      'star' => _copy(t, starred: true),
      'unstar' => _copy(t, starred: false),
      'read' => _copy(t, unread: false),
      'unread' => _copy(t, unread: true),
      'move' => _copy(
        t,
        endsSnooze: true,
        labels: [
          ...labels.where((l) => !const {'INBOX', 'Kevin/Spam', 'TRASH'}.contains(l)),
          label!,
        ],
      ),
      'add_label' => _copy(t, labels: {...labels, label!}.toList()),
      'remove_label' => _copy(t, labels: labels..remove(label)),
      _ => throw ArgumentError(action),
    };
    _threads[threadId] = next;
    return next;
  }

  /// A one-pixel teal PNG stands in for every picture.
  static const _pixel =
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mMQiEn6DwADQgGrrbXyWQAAAABJRU5ErkJggg==';

  @override
  Future<MailImage> messageImage(String messageId, int index) async {
    _check();
    imagesAsked.add('$messageId/$index');
    return const MailImage(contentType: 'image/png', base64Data: _pixel);
  }

  @override
  Future<Uint8List> attachment(String messageId, String attachmentId) async {
    _check();
    return utf8.encode('The file $attachmentId of $messageId');
  }

  @override
  Future<Invitation?> invitation(String messageId) async {
    _check();
    return invitations[messageId];
  }

  @override
  Future<void> answerInvitation(String messageId, String answer, {String note = ''}) async {
    _check();
    invitationAnswers.add('$messageId/$answer/$note');
    invitations[messageId] = invitations[messageId]!.withMyAnswer(answer);
  }

  @override
  Future<void> setSenderImages(String messageId, {required bool always}) async {
    _check();
    if (always) {
      imageSenders.add(messageId);
    } else {
      imageSenders.remove(messageId);
    }
  }

  @override
  Future<List<BlockedSender>> blockedSenders() async {
    _check();
    return [
      for (final MapEntry(:key, :value) in blocked.entries.toList().reversed) BlockedSender(email: key, blockedAt: value),
    ];
  }

  @override
  Future<void> setBlocked(String email, {required bool isBlocked}) async {
    _check();
    if (isBlocked) {
      blocked[email] = DateTime.utc(2026, 12, 5, 17);
    } else {
      blocked.remove(email);
    }
  }

  @override
  Future<SubscriptionList> subscriptions() async {
    _check();
    Subscription from(Address sender, int count, DateTime lastDate) => Subscription(
      accountId: 'a_gmail',
      sender: sender,
      recentCount: count,
      lastDate: lastDate,
      isBlocked: blocked.containsKey(sender.email),
      unsubscribedAt: unsubscribed[sender.email],
    );
    return SubscriptionList(
      days: 90,
      subscriptions: [
        from(
          const Address(name: 'Trailhead Outfitters', email: 'orders@trailhead.example.com'),
          31,
          DateTime.utc(2026, 12, 4, 15),
        ),
        from(
          const Address(name: 'The Weekly Loaf', email: 'news@weeklyloaf.example.com'),
          12,
          DateTime.utc(2026, 12, 5, 11),
        ),
      ],
    );
  }

  @override
  Future<String?> unsubscribe(String accountId, String email) async {
    _check();
    final page = unsubscribePages[email];
    if (page == null) unsubscribed[email] = DateTime.utc(2026, 12, 5, 17);
    return page;
  }

  @override
  Future<KevinMark> verdict(String messageId, String verdict) async {
    _check();
    final id = _threads.keys.firstWhere((k) => messageId.startsWith('m_${k}_'), orElse: () => '');
    final mark = KevinMark(
      verdict: switch (verdict) {
        'not_spam' || 'safe' => Verdict.safe,
        'phishing' => Verdict.phishing,
        _ => Verdict.spam,
      },
    );
    final t = _threads[id];
    if (t != null) {
      // As the API says: spam and phishing move the thread to Kevin/Spam,
      // not_spam moves it back to the inbox, safe only clears the warning.
      // Other labels (user labels, TRASH) are kept.
      final labels = [...t.labels];
      if (verdict == 'spam' || verdict == 'phishing') {
        labels
          ..remove('INBOX')
          ..remove('Kevin/Spam')
          ..add('Kevin/Spam');
      } else if (verdict == 'not_spam' && labels.remove('Kevin/Spam')) {
        labels.add('INBOX');
      }
      _threads[id] = _copy(t, kevin: mark, labels: labels);
    }
    return mark;
  }

  @override
  Future<KevinSummary> summarize(String threadId) => _kevin(
    KevinSummary(
      points: const ['The cabin is booked Jan 16 to 18.', 'Dana: breakfast. Sam: drinks and games.'],
      asksYou: 'Can you bring dinner for Saturday and some firewood?',
      messageCount: _threads[threadId]?.messageCount ?? 1,
      madeAt: DateTime.utc(2026, 12, 5, 15, 42),
    ),
  );

  @override
  Future<BookingList> bookings(String threadId) => _kevin(foundBookings[threadId] ?? const BookingList());

  @override
  Future<List<String>> suggestReplies(String threadId) => _kevin(const [
    'Happy to! Chili and firewood are on me.',
    "I can do dinner, but I'm short on firewood.",
    'Can someone else take dinner?',
  ]);

  @override
  Future<String> write(String instruction, {String? prompt, String? draft, String? threadId}) =>
      _kevin(switch (instruction) {
        'write' => 'Hi Dana,\n\n${prompt ?? ''}\n\nAlex',
        'shorter' => _shorter(draft ?? ''),
        'friendlier' => '${draft ?? ''}\n\nCan\'t wait!',
        'more_formal' => (draft ?? '').replaceAll('Hi ', 'Dear '),
        _ => draft ?? '',
      });

  /// Keeps the greeting and sign-off, and the first sentence of the rest.
  static String _shorter(String draft) {
    String first(String p) {
      final m = RegExp(r'^.*?[.!?](\s|$)', dotAll: true).firstMatch(p);
      return (m?.group(0) ?? p).trim();
    }

    final parts = draft.split('\n\n');
    if (parts.length < 3) return first(draft);
    return [parts.first, first(parts.sublist(1, parts.length - 1).join(' ')), parts.last].join('\n\n');
  }

  @override
  Future<List<Map<String, dynamic>>> proofread(String text) async {
    await _kevin(null);
    final fixes = <Map<String, dynamic>>[];
    for (final (wrong, right) in const [(' got ', ' have '), (' ok ', ' OK ')]) {
      final i = text.indexOf(wrong);
      if (i >= 0) {
        fixes.add({'start': i + 1, 'end': i + wrong.length - 1, 'original': wrong.trim(), 'replacement': right.trim()});
      }
    }
    fixes.sort((a, b) => (a['start'] as int) - (b['start'] as int));
    return fixes;
  }

  @override
  Future<Uint8List?> senderLogo(String threadId) async => null;

  @override
  Future<Settings> settings() async {
    _check();
    return _settings;
  }

  @override
  Future<Settings> saveSettings(Settings settings) async {
    _check();
    return _settings = settings;
  }

  @override
  Future<KevinMemory> kevinMemory() async {
    _check();
    return memory;
  }

  @override
  Future<KevinMemory> changeKevinMemory({required bool isOn}) async {
    _check();
    return memory = KevinMemory(isAvailable: true, isOn: isOn);
  }

  @override
  Future<Connection> connection() async {
    _check();
    return const Connection(tlsGroup: 'X25519MLKEM768', postQuantum: true, via: 'vpn');
  }

  @override
  Future<List<Address>> contacts() async {
    _check();
    return const [dana, sam];
  }

  @override
  Future<Me> me() async {
    _check();
    return Me(userId: 'u_alex', name: 'Alex', accounts: List.of(_accounts));
  }

  @override
  Future<Account> addAccount(AccountCreate account) async {
    _check();
    if (account.password.isEmpty) throw const MailRefused('The provider refused the login.');
    final a = Account(
      id: 'a_${++_nextAccount}',
      kind: account.kind,
      email: account.email,
      displayName: account.displayName,
      status: AccountStatus.syncing,
    );
    _accounts.add(a);
    return a;
  }

  @override
  Future<String?> googleClientId() async {
    _check();
    return googleClient;
  }

  @override
  Future<Account> addGoogleAccount(String code, {String? displayName}) async {
    _check();
    if (code.isEmpty) throw const MailRefused('Google did not accept that login. Try again.');
    googleCodes.add(code);
    return _accounts.first;
  }

  @override
  Future<bool?> sharesGoogleContacts() async {
    _check();
    return googleContactsShared;
  }

  @override
  Future<void> removeAccount(String accountId) async {
    _check();
    _accounts.removeWhere((a) => a.id == accountId);
  }

  @override
  Future<Account> saveSender(String accountId, {required String name, required String signature}) async {
    _check();
    final index = _accounts.indexWhere((a) => a.id == accountId);
    final old = _accounts[index];
    return _accounts[index] = Account(
      id: old.id,
      kind: old.kind,
      email: old.email,
      displayName: old.displayName,
      status: old.status,
      lastSync: old.lastSync,
      providerTlsGroup: old.providerTlsGroup,
      senderName: name,
      signature: signature,
    );
  }

  @override
  Future<String> upload(String filename, Uint8List bytes) async {
    _check();
    final id = 'up_${uploads.length + 1}';
    uploads[id] = filename;
    return id;
  }

  @override
  Future<Draft> saveDraft(Outgoing outgoing, {String? draftId}) async {
    _check();
    final d = Draft(id: draftId ?? 'd_${++_nextDraft}', outgoing: outgoing, savedAt: DateTime.now().toUtc());
    _threads['t_${d.id}'] = _mine('t_${d.id}', outgoing, 'DRAFT', d.savedAt);
    return drafts[d.id] = d;
  }

  @override
  Future<void> deleteDraft(String draftId) async {
    _check();
    drafts.remove(draftId);
    _threads.remove('t_$draftId');
  }

  /// A thread for something the person wrote, so Sent and Drafts show it.
  ThreadSummary _mine(String id, Outgoing o, String label, DateTime at) => ThreadSummary(
        muted: false,
    id: id,
    accountId: o.accountId,
    subject: o.subject,
    participants: const [me_],
    recipients: o.to,
    snippet: o.bodyText.split('\n').firstWhere((l) => l.trim().isNotEmpty, orElse: () => ''),
    lastDate: at,
    unread: false,
    starred: false,
    messageCount: 1,
    labels: [label],
    kevin: const KevinMark(verdict: Verdict.none),
  );

  @override
  Future<String> send(Outgoing outgoing) async {
    _check();
    sent.add(outgoing);
    if (outgoing.draftId != null) {
      drafts.remove(outgoing.draftId);
      _threads.remove('t_${outgoing.draftId}');
    }
    final id = 'm_sent_${sent.length}';
    final replyTo = _threads.keys.where((k) => outgoing.inReplyTo?.startsWith('m_${k}_') ?? false).firstOrNull;
    final t = replyTo == null ? null : _threads[replyTo];
    if (t != null) {
      _threads[t.id] = _copy(t, labels: {...t.labels, 'SENT'}.toList());
    } else {
      _threads['t_$id'] = _mine('t_$id', outgoing, 'SENT', DateTime.now().toUtc());
    }
    return id;
  }

  /// What waits in the outbox. Tests add mail that could not be sent.
  final outboxMail = <OutboxMail>[];

  /// What [takeBack] and [sendNow] were given, as "back/id" and "now/id". Tests read it.
  final outboxCalls = <String>[];

  /// The demo shows a message in Sent at once, and takes it out on Undo.
  final _takeable = <String, Outgoing>{};

  /// Plays a server from before the outbox, which sends at once.
  bool hasOutbox = true;

  @override
  Future<OutboxMail?> sendSoon(Outgoing outgoing) async {
    final messageId = await send(outgoing);
    if (!hasOutbox) return null;
    _takeable['o_$messageId'] = outgoing;
    final seconds = _settings.undoSendSeconds ?? 5;
    return OutboxMail(
      id: 'o_$messageId',
      accountId: outgoing.accountId,
      state: OutboxState.waiting,
      sendAt: DateTime.now().toUtc().add(Duration(seconds: seconds)),
      secondsLeft: seconds,
      isScheduled: false,
      to: outgoing.to,
      subject: outgoing.subject,
      snippet: outgoing.bodyText,
    );
  }

  @override
  Future<OutboxMail> sendLater(Outgoing outgoing, DateTime time) async {
    _check();
    if (!hasOutbox) throw const MailRefused('Your home server needs an update before it can send later.');
    final mail = _scheduled('o_later${_nextScheduled++}', outgoing, time);
    _takeable[mail.id] = outgoing;
    outboxMail.add(mail);
    return mail;
  }

  @override
  Future<OutboxMail> reschedule(String outboxId, DateTime time) async {
    _check();
    final index = outboxMail.indexWhere((mail) => mail.id == outboxId);
    return outboxMail[index] = _scheduled(outboxId, _takeable[outboxId]!, time);
  }

  static OutboxMail _scheduled(String id, Outgoing outgoing, DateTime time) => OutboxMail(
    id: id,
    accountId: outgoing.accountId,
    state: OutboxState.waiting,
    sendAt: time.toUtc(),
    secondsLeft: time.difference(DateTime.now()).inSeconds,
    isScheduled: true,
    to: outgoing.to,
    subject: outgoing.subject,
    snippet: outgoing.bodyText,
  );

  @override
  Future<List<OutboxMail>> outbox() async {
    _check();
    return [...outboxMail];
  }

  @override
  Future<TakenBack> takeBack(String outboxId) async {
    _check();
    outboxCalls.add('back/$outboxId');
    final failed = outboxMail.where((mail) => mail.id == outboxId).firstOrNull;
    outboxMail.remove(failed);
    final outgoing =
        _takeable.remove(outboxId) ??
        Outgoing(accountId: failed!.accountId, to: failed.to, subject: failed.subject, bodyText: failed.snippet);
    sent.remove(outgoing);
    _threads.remove('t_${outboxId.substring('o_'.length)}');
    final draft = await saveDraft(outgoing);
    return TakenBack(draftId: draft.id, threadId: 't_${draft.id}');
  }

  @override
  Future<void> sendNow(String outboxId) async {
    _check();
    outboxCalls.add('now/$outboxId');
    outboxMail.removeWhere((mail) => mail.id == outboxId);
  }

  @override
  Future<SearchPage> search(
    String q, {
    String? account,
    String? from,
    DateTime? after,
    DateTime? before,
    bool? hasAttachment,
    String? label,
    String? cursor,
  }) async {
    _check();
    final tokens = q.toLowerCase().split(RegExp(r'\s+')).where((w) => w.isNotEmpty).toSet();
    final long = tokens.where((w) => w.length > 2).toList();
    // A query of only short words ("ok", "11") still has to match something.
    final words = long.isEmpty ? tokens.toList() : long;
    final hits = <SearchHit>[];
    for (final t in _threads.values) {
      if (t.labels.contains('TRASH')) continue;
      if (from != null && !t.participants.any((p) => p.email == from || p.name == from)) continue;
      if (after != null && t.lastDate.isBefore(after)) continue;
      if (before != null && !t.lastDate.isBefore(before)) continue;
      if (hasAttachment == true && !t.hasAttachment) continue;
      if (label != null && !t.labels.contains(label)) continue;
      final text = '${t.subject} ${t.snippet}';
      final lower = t.snippet.toLowerCase();
      final matches = words.where((w) => text.toLowerCase().contains(w)).toList();
      if (words.isNotEmpty && matches.isEmpty) continue;
      hits.add(
        SearchHit(
          ref: MessageRef(
            messageId: 'm_${t.id}_${t.messageCount}',
            threadId: t.id,
            subject: t.subject,
            from: t.participants.first,
            date: t.lastDate,
          ),
          snippet: t.snippet,
          highlights: _ranges(lower, matches),
        ),
      );
    }
    hits.sort((a, b) => b.ref.date.compareTo(a.ref.date));
    return SearchPage(hits: hits);
  }

  /// Every match of every word, sorted, with overlaps merged.
  static List<(int, int)> _ranges(String text, List<String> words) {
    final all = <(int, int)>[];
    for (final w in words) {
      for (var i = text.indexOf(w); i >= 0; i = text.indexOf(w, i + 1)) {
        all.add((i, i + w.length));
      }
    }
    all.sort((a, b) => a.$1 - b.$1);
    final merged = <(int, int)>[];
    for (final r in all) {
      if (merged.isNotEmpty && r.$1 <= merged.last.$2) {
        final last = merged.removeLast();
        merged.add((last.$1, r.$2 > last.$2 ? r.$2 : last.$2));
      } else {
        merged.add(r);
      }
    }
    return merged;
  }

  @override
  Future<List<Nudge>> nudges() async {
    _check();
    return [...openNudges];
  }

  @override
  Future<void> dismissNudge(String messageId) async {
    _check();
    openNudges.removeWhere((nudge) => nudge.messageId == messageId);
  }

  @override
  Future<Briefing?> briefing() async {
    _check();
    if (!_settings.briefing) return null;
    final live = _threads.values.where((t) => !t.labels.contains('TRASH'));
    final inbox = live.where((t) => t.labels.contains('INBOX'));
    final needs = inbox.where((t) => t.triage?.priority == Priority.needsYou).length;
    final wait = inbox.length - needs;
    final spam = live.where((t) => t.labels.contains('Kevin/Spam')).length;
    return Briefing(
      madeAt: DateTime.utc(2026, 12, 5, 14, 2),
      text:
          '${needs == 1 ? '1 email needs' : '$needs emails need'} you today. '
          '$wait can wait, and $spam went to Kevin/Spam.',
      needsYou: needs,
      canWait: wait,
      spam: spam,
    );
  }

  @override
  Future<AskAnswer> ask(String question, {String? account}) async {
    _check();
    askedQuestions.add(question);
    if (kevinBusy) throw const KevinBusy();
    final found = await search('cabin', account: account);
    return AskAnswer(answer: 'You check in on Friday at 4 PM.', sources: [found.hits.first.ref]);
  }

  /// The questions put to Kevin. Tests read them.
  final askedQuestions = <String>[];

  /// Debug reports "sent" to the demo, newest last. Tests read them.
  final debugReports = <List<String>>[];

  @override
  Future<DebugReport> sendDebugReport({
    required String reason,
    required String appVersion,
    required String platform,
    String? note,
    required List<String> lines,
  }) async {
    _check();
    debugReports.add(lines);
    if (kevinBusy) {
      return DebugReport(id: 'dr_demo', reason: reason, analysisError: 'Kevin is busy. Try again in a minute.');
    }
    return DebugReport(id: 'dr_demo', reason: reason, analysis: 'The log has ${lines.length} lines and no clear error.');
  }

  /// Push a live event, as the server would. Tests and demos call it.
  void emit(MailEvent e) => _events.add(e);

  @override
  Stream<MailEvent> events() => _events.stream;
}
