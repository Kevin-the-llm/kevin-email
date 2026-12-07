import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/platform/mail_watch.dart';
import 'package:kevinmail/platform/notifier.dart';

class _Notes implements MailNotifier {
  final shown = <(String, String, String)>[];
  final cancelled = <String>[];
  @override
  Future<void> show({required String threadId, required String title, required String text}) async =>
      shown.add((threadId, title, text));
  @override
  Future<void> cancel(String threadId) async => cancelled.add(threadId);
  @override
  Future<bool> ask() async => true;
}

ThreadSummary _t(String id, {Priority p = Priority.needsYou, Verdict v = Verdict.ok, bool unread = true, int hour = 0}) =>
    ThreadSummary(
      id: id,
      accountId: 'a',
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

class _Api extends FakeMailApi {
  List<ThreadSummary> page = [];
  final live = StreamController<MailEvent>.broadcast();
  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async =>
      ThreadPage(threads: page);
  @override
  Stream<MailEvent> events() => live.stream;
}

MailEvent _e(String type, [String? thread]) =>
    MailEvent(id: '1', type: type, at: DateTime.utc(2026), threadId: thread);

void main() {
  test('rings for new mail that needs you, once, and never for spam', () async {
    final api = _Api()..page = [_t('old')];
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    expect(notes.shown, isEmpty, reason: 'mail already there does not ring');

    api.page = [
      _t('old'),
      _t('new'),
      _t('later', p: Priority.canWait),
      _t('spam', v: Verdict.spam),
      _t('read', unread: false),
      _t('fish', v: Verdict.phishing, p: Priority.canWait),
    ];
    api.live.add(_e('thread.new', 'new'));
    await Future<void>.delayed(const Duration(milliseconds: 10));
    expect(notes.shown, [
      ('new', 'Dana', 'Subject new'),
      ('fish', 'Kevin: this may be phishing', 'Links and pictures are off. Open it to see why.'),
    ]);

    api.live.add(_e('thread.new', 'new'));
    await Future<void>.delayed(const Duration(milliseconds: 10));
    expect(notes.shown, hasLength(2));

    api.live.add(_e('thread.removed', 'new'));
    await Future<void>.delayed(const Duration(milliseconds: 10));
    expect(notes.cancelled, ['new']);
    await watch.stop();
  });

  test('a new reply in a thread that already rang rings again', () async {
    final api = _Api()..page = [_t('t')];
    final notes = _Notes();
    final watch = MailWatch(api: api, notifier: notes, settle: Duration.zero);
    await watch.start();
    api.page = [_t('t', hour: 5)];
    api.live.add(_e('thread.updated', 't'));
    await Future<void>.delayed(const Duration(milliseconds: 10));
    expect(notes.shown.map((n) => n.$1), ['t']);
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
}
