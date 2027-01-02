import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/http_mail_api.dart';
import 'package:kevinmail/data/kevin_login.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/mail_cache.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/data/secret_store.dart';

import 'fake_home_http.dart';

String example(String name) => File('../shared/api/examples/$name.json').readAsStringSync();

void main() {
  late FakeHomeHttp http;
  late HttpMailApi api;
  late MemorySealedBox box;

  setUp(() {
    http = FakeHomeHttp();
    box = MemorySealedBox();
    final store = MemorySecretStore()..values['kevin.signed_in'] = '1';
    final login = KevinLogin(http: http, authBase: 'https://kevin.example.com', store: store);
    http.on('/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 't1'}));
    api = HttpMailApi(base: 'https://mail.example.com', http: http, login: login, cache: MailCache(box));
  });

  List<Sent> mail() => http.sent.where((s) => s.url.host == 'mail.example.com').toList();

  test('threads: view name, bearer token, and the example parses', () async {
    http.on('/v1/threads', (_) => HomeResponse(200, example('ThreadPage')));
    final page = await api.threads(MailView.kevinSpam, account: 'a1');
    expect(page.threads, hasLength(3));
    final s = mail().single;
    expect(s.url.queryParameters, {'view': 'kevin_spam', 'account': 'a1'});
    expect(s.headers['Authorization'], 'Bearer t1');
  });

  test('Trash: what was deleted from a thread, and an older server', () async {
    http.on('/v1/threads/t1', (_) => HomeResponse(200, example('Thread')));
    await api.thread('t1', trash: true);
    expect(mail().single.url.queryParameters, {'trash': 'true'});
    http.on('/v1/threads', (_) => FakeHomeHttp.json(400, {'error': 'view must be one of'}));
    await expectLater(api.threads(MailView.trash), throwsA(isA<NotBuiltYet>()));
  });

  test('snooze: the time in UTC, and an older server', () async {
    final summary = {...(jsonDecode(example('ThreadPage')) as Map)['threads'][0] as Map, 'snoozed_until': '2026-12-06T14:00:00Z'};
    http.on('/v1/threads/t1/actions', (_) => FakeHomeHttp.json(200, summary));
    final until = DateTime.utc(2026, 12, 6, 14);
    expect((await api.act('t1', 'snooze', until: until.toLocal())).snoozedUntil, until);
    expect(jsonDecode(mail().single.body!), {'action': 'snooze', 'until': '2026-12-06T14:00:00.000Z'});

    http.on('/v1/threads/t2/actions', (_) => FakeHomeHttp.json(400, {'error': 'action must be one of archive'}));
    await expectLater(api.act('t2', 'snooze', until: until),
        throwsA(isA<MailRefused>().having((e) => e.message, 'message', contains('needs an update'))));
    http.on('/v1/threads', (_) => FakeHomeHttp.json(400, {'error': 'view must be one of'}));
    await expectLater(api.threads(MailView.snoozed), throwsA(isA<NotBuiltYet>()));
  });

  test("labels: the person's own, without the folders that Gmail adds", () async {
    http.on('/v1/me', (_) => HomeResponse(200, example('Me')));
    final account = (await api.me()).accounts.single;
    Map<String, Object> folder(String name, String role) => {'id': name, 'name': name, 'role': role, 'unread': 0};
    http.on(
      '/v1/accounts/${account.id}/folders',
      (_) => FakeHomeHttp.json(200, {
        'folders': [
          folder('INBOX', 'inbox'),
          folder('Work', 'label'),
          folder('[Gmail]/Important', 'label'),
          folder('Kevin/Spam', 'kevin_spam'),
          folder('bills', 'label'),
        ],
      }),
    );
    expect(await api.labels(), {
      account.id: ['bills', 'Work'],
    });

    http.on('/v1/threads', (_) => HomeResponse(200, example('ThreadPage')));
    await api.labelled(MailLabel(accountId: account.id, name: 'Work'));
    expect(mail().last.url.queryParameters, {'view': 'folder', 'folder': 'Work', 'account': account.id});
  });

  test("Google's client id: from home, none set up, and an older server", () async {
    http.on('/v1/google/sign-in', (_) => FakeHomeHttp.json(200, {'client_id': 'home-client'}));
    expect(await api.googleClientId(), 'home-client');
    http.answers['/v1/google/sign-in'] = [(_) => FakeHomeHttp.json(200, {'client_id': null})];
    expect(await api.googleClientId(), isNull);
    http.answers['/v1/google/sign-in'] = [(_) => FakeHomeHttp.json(404, {'error': 'not found'})];
    expect(await api.googleClientId(), isNull);
  });

  test('whether Google shares contacts, and an older server', () async {
    http.on('/v1/google/contacts', (_) => FakeHomeHttp.json(200, {'shared': true}));
    expect(await api.sharesGoogleContacts(), isTrue);
    http.answers['/v1/google/contacts'] = [(_) => FakeHomeHttp.json(404, {'error': 'not found'})];
    expect(await api.sharesGoogleContacts(), isNull);
  });

  test("Google's code goes home once, with a name only when there is one", () async {
    final account = {
      'id': 'a1',
      'kind': 'gmail',
      'email': 'alex@example.com',
      'display_name': 'Alex',
      'status': 'syncing',
      'last_sync': null,
      'provider_tls_group': null,
    };
    http.on('/v1/google/sign-in', (_) => FakeHomeHttp.json(200, account));
    http.on('/v1/google/sign-in', (_) => FakeHomeHttp.json(201, account));
    expect((await api.addGoogleAccount('one-time')).id, 'a1');
    await api.addGoogleAccount('another', displayName: 'Work');
    expect(mail().map((s) => s.json), [
      {'code': 'one-time'},
      {'code': 'another', 'display_name': 'Work'},
    ]);
  });

  test('a task from an email, its undo, and the thread of a link', () async {
    http.on('/v1/threads/t1/task', (_) => HomeResponse(200, example('EmailTask')));
    final task = await api.makeTask('t1', again: true);
    http.on('/v1/tasks/${task.id}', (_) => const HomeResponse(204, ''));
    await api.deleteTask(task.id);
    expect(mail().first.json, {'again': true});
    expect(mail().last.method, 'DELETE');

    http.on('/v1/messages/m_1/thread', (_) => FakeHomeHttp.json(200, {'thread_id': 't1'}));
    expect(await api.threadOfMessage('m_1'), 't1');
    http.on('/v1/messages/m_2/thread', (_) => FakeHomeHttp.json(404, {'error': 'not found'}));
    await expectLater(api.threadOfMessage('m_2'), throwsA(isA<MailRefused>()));
  });

  test('a 401 renews the token once and repeats the call', () async {
    http.answers['/api/auth/refresh'] = [
      (_) => FakeHomeHttp.json(200, {'token': 't1'}),
      (_) => FakeHomeHttp.json(200, {'token': 't2'}),
    ];
    http.on('/v1/threads/x/actions', (_) => FakeHomeHttp.json(401, {'error': 'sign in again'}));
    http.on('/v1/threads/x/actions', (r) {
      expect(r.headers['Authorization'], 'Bearer t2');
      return HomeResponse(200, jsonEncode((jsonDecode(example('ThreadPage')) as Map)['threads'][0]));
    });
    final t = await api.act('x', 'archive');
    expect(t.id, isNotEmpty);
    expect(mail().map((s) => s.json), [
      {'action': 'archive'},
      {'action': 'archive'},
    ]);
  });

  test('two 401s is SignInAgain', () async {
    http.on('/v1/settings', (_) => FakeHomeHttp.json(401, {'error': 'sign in again'}));
    await expectLater(api.settings(), throwsA(isA<SignInAgain>()));
  });

  test('errors map to the contract', () async {
    http.on('/v1/kevin/summary', (_) => FakeHomeHttp.json(503, {'error': 'busy'}));
    await expectLater(api.summarize('t'), throwsA(isA<KevinBusy>()));
    http.on('/v1/kevin/ask', (_) => FakeHomeHttp.json(501, {}));
    await expectLater(api.ask('when?'), throwsA(isA<NotBuiltYet>()));
    http.on('/v1/send', (_) => FakeHomeHttp.json(502, {'error': 'Gmail said no.'}));
    final out = Outgoing(accountId: 'a', to: const [Address(email: 'd@example.com')], subject: 's', bodyText: 'b');
    await expectLater(api.send(out),
        throwsA(isA<MailRefused>().having((e) => e.message, 'message', 'Gmail said no.')));
    http.on('/v1/me', (_) => const HomeResponse(500, '<html>oops</html>'));
    await expectLater(api.me(), throwsA(isA<MailError>()));
  });

  test('pictures come from the home server; always-show is a PUT', () async {
    http.on('/v1/messages/m1/images/2',
        (_) => FakeHomeHttp.json(200, {'content_type': 'image/png', 'data': 'iVBORw0KGgo='}));
    final image = await api.messageImage('m1', 2);
    expect(image.dataUrl, 'data:image/png;base64,iVBORw0KGgo=');
    http.on('/v1/messages/m1/sender-images', (_) => FakeHomeHttp.json(200, {'always': true}));
    await api.setSenderImages('m1', always: true);
    expect(http.sent.last.method, 'PUT');
    expect(http.sent.last.json, {'always': true});
  });

  test('a send with no answer says it may have gone, not "not home"', () async {
    http.on('/v1/send', (_) => throw const NoAnswer());
    final out = Outgoing(accountId: 'a', to: const [Address(email: 'd@example.com')], subject: 's', bodyText: 'b');
    await expectLater(api.send(out),
        throwsA(isA<MailRefused>().having((e) => e.message, 'message', HttpMailApi.maybeSent)));
  });

  group('the outbox', () {
    const out = Outgoing(accountId: 'a', to: [Address(email: 'd@example.com')], subject: 's', bodyText: 'b');
    const waiting = {
      'id': 'o_1',
      'account_id': 'a',
      'state': 'waiting',
      'send_at': '2026-12-05T15:00:07Z',
      'seconds_left': 5,
      'scheduled': false,
      'to': [{'email': 'd@example.com'}],
      'subject': 's',
      'snippet': 'b',
    };

    test('a try without an answer is repeated with the same key', () async {
      http.on('/v1/outbox', (_) => throw const NoAnswer());
      http.on('/v1/outbox', (_) => FakeHomeHttp.json(201, waiting));
      final mail = await api.sendSoon(out);
      expect((mail!.id, mail.secondsLeft), ('o_1', 5));
      final keys = [
        for (final request in http.sent)
          if (request.url.path == '/v1/outbox') request.headers['Idempotency-Key'],
      ];
      expect(keys, hasLength(2));
      expect(keys.toSet().single, hasLength(24));
    });

    test('two tries without an answer say it may have gone', () async {
      http.on('/v1/outbox', (_) => throw const NoAnswer());
      await expectLater(
        api.sendSoon(out),
        throwsA(isA<MailRefused>().having((e) => e.message, 'message', HttpMailApi.maybeSent)),
      );
    });

    test('an older server sends at once and has no outbox', () async {
      http.on('/v1/send', (_) => FakeHomeHttp.json(200, {'message_id': 'm1'}));
      expect(await api.sendSoon(out), isNull);
      expect(http.sent.last.url.path, '/v1/send');
      expect(await api.outbox(), isEmpty);
    });

    test('a chosen time goes along in UTC, and never falls back to sending at once', () async {
      final time = DateTime.utc(2026, 12, 6, 14);
      http.on('/v1/outbox', (_) => FakeHomeHttp.json(201, waiting));
      await api.sendLater(out, time.toLocal());
      expect((http.sent.last.json as Map)['send_at'], '2026-12-06T14:00:00.000Z');
      http.on('/v1/outbox/o_1', (_) => FakeHomeHttp.json(200, waiting));
      await api.reschedule('o_1', time);
      expect(http.sent.last.json, {'send_at': '2026-12-06T14:00:00.000Z'});

      http.answers['/v1/outbox'] = [(_) => FakeHomeHttp.json(404, {'error': 'not found'})];
      await expectLater(api.sendLater(out, time), throwsA(isA<MailRefused>()));
      expect(http.sent.last.url.path, '/v1/outbox');
    });

    test('taking back, and too late for it', () async {
      http.on('/v1/outbox/o_1', (_) => FakeHomeHttp.json(200, {'draft_id': 'm1', 'thread_id': 't1'}));
      http.on('/v1/outbox/o_1', (_) => FakeHomeHttp.json(409, {'error': 'sent', 'code': 'already_sent'}));
      expect((await api.takeBack('o_1')).threadId, 't1');
      await expectLater(api.takeBack('o_1'), throwsA(isA<MailRefused>()));
    });
  });

  test('an invitation is read and answered', () async {
    http.on('/v1/messages/m1/invitation', (_) => FakeHomeHttp.json(200, {'invitation': null}));
    expect(await api.invitation('m1'), isNull);
    http.on('/v1/messages/m1/invitation/answer', (_) => FakeHomeHttp.json(200, {'message_id': 'm2'}));
    await api.answerInvitation('m1', 'accepted', note: 'I bring wine');
    expect(http.sent.last.json, {'answer': 'accepted', 'note': 'I bring wine'});
    await api.answerInvitation('m1', 'declined');
    expect(http.sent.last.json, {'answer': 'declined'});
  });

  test('a send that home is not sure of says it may have gone', () async {
    http.on('/v1/send', (_) => FakeHomeHttp.json(409,
        {'error': 'The connection broke while sending. Look in Sent.', 'code': 'maybe_sent'}));
    final out = Outgoing(accountId: 'a', to: const [Address(email: 'd@example.com')], subject: 's', bodyText: 'b');
    await expectLater(api.send(out),
        throwsA(isA<MailRefused>().having((e) => e.message, 'message', HttpMailApi.maybeSent)));
  });

  test('a 503 is told apart by its code, and never signs out', () async {
    http.on('/v1/kevin/summary', (_) => FakeHomeHttp.json(503,
        {'error': "Can't check your login right now. Try again in a minute.", 'code': 'login_check_down'}));
    await expectLater(api.summarize('t'),
        throwsA(isA<MailRefused>().having((e) => e.message, 'message', contains('login'))));

    http.answers.remove('/v1/kevin/summary');
    http.on('/v1/kevin/summary', (_) => FakeHomeHttp.json(503, {'error': 'busy', 'code': 'kevin_busy'}));
    await expectLater(api.summarize('t'), throwsA(isA<KevinBusy>()));

    http.answers.remove('/v1/kevin/summary');
    http.on('/v1/kevin/summary', (_) => FakeHomeHttp.json(503, {'error': 'busy', 'code': 'something_new'}));
    await expectLater(api.summarize('t'), throwsA(isA<KevinBusy>()));

    http.on('/v1/settings', (_) => FakeHomeHttp.json(503, {'error': 'x', 'code': 'login_check_down'}));
    await expectLater(api.settings(), throwsA(isA<MailRefused>()));
    http.on('/v1/me', (_) => FakeHomeHttp.json(503, {'error': 'x'}));
    await expectLater(api.me(), throwsA(isA<MailError>()));
    expect(await api.login.hasLogin(), isTrue);
  });

  test('a debug report is a POST with the log, and the example parses', () async {
    http.on('/v1/debug-reports', (_) => HomeResponse(201, example('DebugReport')));
    final report = await api.sendDebugReport(
      reason: 'crash',
      appVersion: '0.7.0',
      platform: 'android 35 Pixel 8',
      lines: ['one', 'two'],
    );
    expect(report.id, startsWith('dr_'));
    final s = mail().single;
    expect(s.method, 'POST');
    expect(s.json, {
      'reason': 'crash',
      'app_version': '0.7.0',
      'platform': 'android 35 Pixel 8',
      'lines': ['one', 'two'],
    });
  });

  test('a server too old for debug reports says so', () async {
    http.on('/v1/debug-reports', (_) => FakeHomeHttp.json(404, {'error': 'not found'}));
    expect(
      () => api.sendDebugReport(reason: 'manual', appVersion: '0.7.0', platform: 'web', lines: ['x']),
      throwsA(isA<MailRefused>().having((e) => e.message, 'message', contains('too old'))),
    );
  });

  test('briefing is null before the first one', () async {
    expect(await api.briefing(), isNull);
  });

  test('an older server has no nudges', () async {
    expect(await api.nudges(), isEmpty);
  });

  test('search sends only the filters given', () async {
    http.on('/v1/search', (_) => HomeResponse(200, example('SearchPage')));
    await api.search('cabin', after: DateTime(2026, 1, 2), hasAttachment: true);
    expect(mail().single.url.queryParameters,
        {'q': 'cabin', 'after': '2026-01-02', 'has_attachment': 'true'});
  });

  test('away from home, the first page and opened threads come from the cache', () async {
    http.on('/v1/threads', (_) => HomeResponse(200, example('ThreadPage')));
    http.on('/v1/threads/t_cabin', (_) => HomeResponse(200, example('Thread')));
    await api.threads(MailView.forYou);
    await api.thread('t_cabin');
    expect(api.offline.value, isFalse);

    http.down = true;
    final page = await api.threads(MailView.forYou);
    expect(page.threads, hasLength(3));
    expect(page.nextCursor, isNull);
    expect((await api.thread('t_cabin')).messages, isNotEmpty);
    expect(api.offline.value, isTrue);
    await expectLater(api.thread('never_opened'), throwsA(isA<NotHome>()));
    await expectLater(api.threads(MailView.unread), throwsA(isA<NotHome>()));
    expect((await api.keptThreads(MailView.forYou))!.threads, hasLength(3));
  });

  test('events: one connection, Last-Event-ID, JSON events', () async {
    final first = StreamController<List<int>>();
    http.streamAnswers.add((req) {
      expect(req.headers['Accept'], 'text/event-stream');
      expect(req.headers.containsKey('Last-Event-ID'), isFalse);
      return HomeStream(200, first.stream, () async => first.close());
    });
    final got = <MailEvent>[];
    final a = api.events().listen(got.add);
    final b = api.events().listen((_) {});
    await pumpEventQueue();
    first.add(utf8.encode(': keepalive\n\nid: 7\ndata: ${example('Event').replaceAll('\n', '')}\n\n'));
    first.add(utf8.encode('data: not json\n\n'));
    await pumpEventQueue();
    expect(got.single.mark!.verdict, Verdict.phishing);
    expect(http.streams, hasLength(1));
    await a.cancel();
    await b.cancel();
  });
}
