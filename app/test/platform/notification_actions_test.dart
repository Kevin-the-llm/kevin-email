import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/platform/notification_actions.dart';
import 'package:kevinmail/platform/notifier.dart';

class _Shown {
  _Shown(this.threadId, this.title, this.text, this.actions, this.quiet);
  final String threadId, title, text;
  final List<String> actions;
  final bool quiet;
}

class _Notes implements MailNotifier {
  final shown = <_Shown>[];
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
    shown.add(_Shown(threadId, title, text, actions, quiet));
  }

  @override
  Future<void> cancel(String threadId) async => cancelled.add(threadId);
  @override
  Future<void> cancelAll() async {}
  @override
  Future<bool> ask() async => true;
}

/// A mail service whose archive never answers, like the hang after an
/// expired login.
class _StuckApi extends FakeMailApi {
  @override
  Future<ThreadSummary> act(String threadId, String action, {String? label, DateTime? until}) =>
      Completer<ThreadSummary>().future;
}

/// A mail service that sends, but then can't mark the thread read.
class _ReadFailsApi extends FakeMailApi {
  @override
  Future<ThreadSummary> act(String threadId, String action, {String? label, DateTime? until}) async =>
      throw const NotHome();
}

/// A mail service whose send never answers.
class _SendStuckApi extends FakeMailApi {
  @override
  Future<String> send(Outgoing outgoing) => Completer<String>().future;
}

Future<ThreadSummary> _summary(FakeMailApi api, String threadId) async {
  final page = await api.threads(MailView.all);
  return page.threads.firstWhere((thread) => thread.id == threadId);
}

void main() {
  test('Archive takes the thread out of the Inbox and the notification down', () async {
    final api = FakeMailApi();
    final notes = _Notes();
    await NotificationActions(api: api, notifier: notes).handle('t_cabin', 'archive');
    expect((await _summary(api, 't_cabin')).labels, isNot(contains('INBOX')));
    expect(notes.cancelled, ['t_cabin']);
    expect(notes.shown, isEmpty);
  });

  test('Mark as read marks it read and takes the notification down', () async {
    final api = FakeMailApi();
    final notes = _Notes();
    expect((await _summary(api, 't_cabin')).unread, isTrue);
    await NotificationActions(api: api, notifier: notes).handle('t_cabin', 'read');
    expect((await _summary(api, 't_cabin')).unread, isFalse);
    expect(notes.cancelled, ['t_cabin']);
  });

  test('Reply goes to the newest sender only, as typed, then marks it read', () async {
    final api = FakeMailApi();
    final notes = _Notes();
    final thread = await api.thread('t_cabin');
    await NotificationActions(api: api, notifier: notes).handle('t_cabin', 'reply', replyText: 'Sounds good!');

    final sent = api.sent.single;
    expect(sent.to.map((address) => address.email), [thread.messages.last.from.email]);
    expect(sent.bodyText, 'Sounds good!');
    expect(sent.subject, startsWith('Re: '));
    expect(sent.inReplyTo, thread.messages.last.id);
    expect(sent.accountId, thread.accountId);
    expect((await _summary(api, 't_cabin')).unread, isFalse);
    expect(notes.cancelled, ['t_cabin']);
  });

  test('phishing never gets a reply, and the typed words are kept', () async {
    final api = FakeMailApi();
    final notes = _Notes();
    await NotificationActions(api: api, notifier: notes).handle('t_parcel', 'reply', replyText: 'here is my card');
    expect(api.sent, isEmpty);
    expect(notes.cancelled, isEmpty);
    expect(notes.shown.single.title, "Couldn't send your reply");
    expect(notes.shown.single.text, contains('here is my card'));
  });

  test('an expired login says to sign in again, quietly and with no buttons', () async {
    final api = FakeMailApi(signedOut: true);
    final notes = _Notes();
    await NotificationActions(api: api, notifier: notes).handle('t_cabin', 'archive');
    final shown = notes.shown.single;
    expect(shown.threadId, 't_cabin');
    expect(shown.title, 'Sign in again to archive');
    expect(shown.actions, isEmpty);
    expect(shown.quiet, isTrue);
    expect(notes.cancelled, isEmpty);
  });

  test('a call that never answers gives up instead of hanging', () async {
    final notes = _Notes();
    final actions = NotificationActions(
        api: _StuckApi(), notifier: notes, timeout: const Duration(milliseconds: 20));
    await actions.handle('t_cabin', 'read').timeout(const Duration(seconds: 2));
    expect(notes.shown.single.title, "Couldn't mark as read");
    expect(notes.shown.single.text, contains("couldn't reach home"));
  });

  test('a sent reply counts as sent even if marking it read fails', () async {
    final api = _ReadFailsApi();
    final notes = _Notes();
    await NotificationActions(api: api, notifier: notes).handle('t_cabin', 'reply', replyText: 'Yes');
    expect(api.sent, hasLength(1));
    expect(notes.shown, isEmpty, reason: 'no "couldn\'t send", which would get it sent twice');
    expect(notes.cancelled, ['t_cabin']);
  });

  test('a reply with no answer in time may have gone, and says so', () async {
    final notes = _Notes();
    final actions = NotificationActions(
        api: _SendStuckApi(), notifier: notes, timeout: const Duration(milliseconds: 20));
    await actions.handle('t_cabin', 'reply', replyText: 'Yes').timeout(const Duration(seconds: 2));
    expect(notes.shown.single.text, startsWith(NotificationActions.maybeSent));
  });

  test('an unknown button does nothing to the mail', () async {
    final api = FakeMailApi();
    final notes = _Notes();
    await NotificationActions(api: api, notifier: notes).handle('t_cabin', 'trash');
    expect((await _summary(api, 't_cabin')).labels, contains('INBOX'));
    expect(notes.cancelled, isEmpty);
  });
}
