import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/platform/mail_watch.dart';
import 'package:kevinmail/platform/notifier.dart';

class _Notes implements MailNotifier {
  final shown = <(String, String, String)>[];
  final pictures = <(Uint8List?, String?)>[];
  final buttons = <List<String>>[];
  final quiet = <bool>[];
  final cancelled = <String>[];
  @override
  Future<void> show({
    required String threadId,
    required String title,
    required String text,
    Uint8List? logo,
    String? letter,
    List<String> actions = allActions,
    bool quiet = false,
  }) async {
    shown.add((threadId, title, text));
    pictures.add((logo, letter));
    buttons.add(actions);
    this.quiet.add(quiet);
  }
  @override
  Future<void> cancel(String threadId) async => cancelled.add(threadId);
  @override
  Future<void> cancelAll() async {}
  @override
  Future<bool> ask() async => true;
}

ThreadSummary _t(
  String id, {
  Priority p = Priority.needsYou,
  Verdict v = Verdict.ok,
  bool unread = true,
  int hour = 0,
  String account = 'a',
}) =>
    ThreadSummary(
      id: id,
      accountId: account,
      subject: 'Subject $id',
      participants: const [Address(name: 'Dana', email: 'd@example.com')],
      snippet: '',
      lastDate: DateTime.utc(2026, 1, 1, hour),
      unread: unread,
      starred: false,
      messageCount: 1,
      labels: const [],
      kevin: KevinMark(verdict: v),
      triage: Triage(priority: p),
    );

Account _account(String id, {DateTime? lastSync}) => Account(
      id: id,
      kind: ProviderKind.imap,
      email: '$id@example.com',
      displayName: id,
      status: lastSync == null ? AccountStatus.syncing : AccountStatus.connected,
      lastSync: lastSync,
    );

class _Api extends FakeMailApi {
  List<ThreadSummary> page = [];
  String? nextCursor;
  List<Account> accounts = [_account('a', lastSync: DateTime.utc(2026))];
  @override
  Future<Me> me() async => Me(userId: 'u', name: 'Alex', accounts: accounts);
  final views = <MailView>[];
  final logos = <String, Uint8List>{};
  final logoAsks = <String>[];
  @override
  Future<Uint8List?> senderLogo(String threadId) async {
    logoAsks.add(threadId);
    return logos[threadId];
  }
  final live = StreamController<MailEvent>.broadcast();
  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async {
    views.add(view);
    return ThreadPage(threads: page, nextCursor: nextCursor);
  }
  @override
  Stream<MailEvent> events() => live.stream;
}

MailEvent _e(String type, [String? thread, KevinMark? mark]) =>
    MailEvent(id: '1', type: type, at: DateTime.utc(2026), threadId: thread, mark: mark);

/// Long enough for a look at the Inbox, also on a busy computer.
Future<void> _settle() => Future<void>.delayed(const Duration(milliseconds: 100));

void main() {
  test('rings for every new Inbox mail, once, and never for spam', () async {
    final api = _Api()..page = [_t('old')];
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    expect(notes.shown, isEmpty, reason: 'mail already there does not ring');
    expect(api.views, [MailView.inbox]);

    api.page = [
      _t('old'),
      _t('new'),
      _t('later', p: Priority.canWait),
      _t('spam', v: Verdict.spam),
      _t('read', unread: false),
      _t('fish', v: Verdict.phishing, p: Priority.canWait),
    ];
    api.live.add(_e('thread.new', 'new'));
    await _settle();
    expect(notes.shown, [
      ('new', 'Dana', 'Subject new'),
      ('later', 'Dana', 'Subject later'),
      ('fish', 'Dana', 'Subject fish'),
    ]);

    api.live.add(_e('thread.new', 'new'));
    await _settle();
    expect(notes.shown, hasLength(3));

    api.live.add(_e('thread.removed', 'new'));
    await _settle();
    expect(notes.cancelled, ['new']);
    await watch.stop();
  });

  test('rings before Kevin has read the mail', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    api.page = [
      ThreadSummary(
        id: 'fresh',
        accountId: 'a',
        subject: 'Hello',
        participants: const [Address(name: 'Dana', email: 'd@example.com')],
        snippet: '',
        lastDate: DateTime.utc(2026),
        unread: true,
        starred: false,
        messageCount: 1,
        labels: const [],
        kevin: const KevinMark(verdict: Verdict.checking),
      ),
    ];
    api.live.add(_e('thread.new', 'fresh'));
    await _settle();
    expect(notes.shown, [('fresh', 'Dana', 'Hello')]);
    await watch.stop();
  });

  test('only Needs you: waits for Kevin, then rings once', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero)..onlyNeedsYou = true;
    await watch.start();

    api.page = [_t('later', p: Priority.canWait), _t('new', p: Priority.canWait)];
    api.live.add(_e('thread.new', 'new'));
    await _settle();
    expect(notes.shown, isEmpty);

    api.page = [_t('later', p: Priority.canWait), _t('new')];
    api.live.add(_e('thread.updated', 'new'));
    await _settle();
    expect(notes.shown.map((n) => n.$1), ['new']);
    await watch.stop();
  });

  test('Kevin calling it spam takes the notification down', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    api.page = [_t('ad', v: Verdict.checking)];
    api.live.add(_e('thread.new', 'ad'));
    await _settle();
    expect(notes.shown.map((n) => n.$1), ['ad']);

    // The spam move takes it out of the Inbox.
    api.page = [];
    api.live.add(_e('mark.updated', 'ad', const KevinMark(verdict: Verdict.spam)));
    await _settle();
    expect(notes.cancelled, ['ad']);
    await watch.stop();
  });

  test('a spam mark that comes while a look is on its way still wins', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();

    // The page the look gets is from before Kevin's mark.
    api.page = [_t('ad', v: Verdict.checking)];
    api.live.add(_e('mark.updated', 'ad', const KevinMark(verdict: Verdict.spam)));
    await _settle();
    expect(notes.shown, isEmpty);
    await watch.stop();
  });

  test('phishing found after it rang quietly drops the Reply button', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    api.page = [_t('bank', v: Verdict.checking)];
    api.live.add(_e('thread.new', 'bank'));
    await _settle();

    api.page = [_t('bank', v: Verdict.phishing)];
    api.live.add(_e('mark.updated', 'bank', const KevinMark(verdict: Verdict.phishing)));
    await _settle();
    expect(notes.shown, [('bank', 'Dana', 'Subject bank'), ('bank', 'Dana', 'Subject bank')]);
    expect(notes.buttons, [
      ['archive', 'read', 'reply'],
      ['archive', 'read'],
    ], reason: 'phishing has no Reply button');
    expect(notes.quiet, [false, true], reason: 'the update does not ring again');

    api.live.add(_e('thread.updated', 'bank'));
    await _settle();
    expect(notes.shown, hasLength(2), reason: 'the update happens once');
    await watch.stop();
  });

  test('mail read elsewhere takes the notification down', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    api.page = [_t('t')];
    api.live.add(_e('thread.new', 't'));
    await _settle();

    api.page = [_t('t', unread: false)];
    api.live.add(_e('thread.updated', 't'));
    await _settle();
    expect(notes.cancelled, ['t']);
    await watch.stop();
  });

  test('a new reply in a thread that already rang rings again', () async {
    final api = _Api()..page = [_t('t')];
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    api.page = [_t('t', hour: 5)];
    api.live.add(_e('thread.updated', 't'));
    await _settle();
    expect(notes.shown.map((n) => n.$1), ['t']);
    await watch.stop();
  });

  test('the old mail of a mailbox that was just added does not ring', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();

    api.accounts = [...api.accounts, _account('added')];
    api.page = [_t('old1', account: 'added'), _t('friend')];
    api.live.add(_e('thread.new', 'old1'));
    await _settle();
    expect(notes.shown.map((n) => n.$1), ['friend'], reason: 'the other mailbox still rings');

    api.accounts = [api.accounts.first, _account('added', lastSync: DateTime.utc(2026))];
    api.page = [_t('old2', account: 'added'), ...api.page];
    api.live.add(_e('account.status'));
    await _settle();
    expect(notes.shown, hasLength(1), reason: 'the last old mail came with the end of the first read');

    api.page = [_t('new', account: 'added'), ...api.page];
    api.live.add(_e('thread.new', 'new'));
    await _settle();
    expect(notes.shown.map((n) => n.$1), ['friend', 'new']);
    await watch.stop();
  });

  test('only Needs you: old mail of a new mailbox stays silent when Kevin sorts it later', () async {
    final api = _Api();
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero)..onlyNeedsYou = true;
    await watch.start();

    api.accounts = [...api.accounts, _account('added', lastSync: DateTime.utc(2026))];
    api.page = [_t('old', account: 'added', p: Priority.canWait)];
    api.live.add(_e('account.status'));
    await _settle();

    api.page = [_t('old', account: 'added')];
    api.live.add(_e('thread.updated', 'old'));
    await _settle();
    expect(notes.shown, isEmpty);
    await watch.stop();
  });

  test('older mail that moves up into the first page does not ring', () async {
    final api = _Api()
      ..page = [_t('second', hour: 9), _t('first', hour: 8)]
      ..nextCursor = 'more';
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();

    api.page = [_t('first', hour: 8), _t('older', hour: 7)];
    api.live.add(_e('thread.updated', 'second'));
    await _settle();
    expect(notes.shown, isEmpty);
    await watch.stop();
  });

  test('a lost login stops the watch and says so', () async {
    final api = _Api();
    var out = false;
    final watch = MailWatch(api: api, notifier: _Notes())..onSignedOut = () => out = true;
    await watch.start();
    api.live.addError(const SignInAgain());
    await Future<void>.delayed(Duration.zero);
    expect(out, isTrue);
    expect(watch.running, isFalse);
  });

  test('the picture is the sender logo, else their first letter', () async {
    final api = _Api();
    final logo = Uint8List.fromList([0x89, 0x50, 0x4e, 0x47]);
    api.logos['brand'] = logo;
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    api.page = [_t('brand'), _t('friend'), _t('fish', v: Verdict.phishing)];
    api.live.add(_e('thread.new', 'brand'));
    await _settle();
    expect(notes.pictures, [(logo, 'D'), (null, 'D'), (null, 'D')]);
    expect(api.logoAsks, ['brand', 'friend', 'fish'], reason: 'phishing gets its picture like any mail');
    await watch.stop();
  });

  test('first letter is a letter or digit, upper case', () {
    expect(MailWatch.firstLetter('dana'), 'D');
    expect(MailWatch.firstLetter('  émile'), 'É');
    expect(MailWatch.firstLetter('3M'), '3');
    expect(MailWatch.firstLetter('"Quoted"'), isNull);
    expect(MailWatch.firstLetter(''), isNull);
  });
}
