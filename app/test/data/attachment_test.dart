import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/http_mail_api.dart';
import 'package:kevinmail/data/kevin_login.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/secret_store.dart';

import 'fake_home_http.dart';

HomeStream answer(int status, List<List<int>> parts) =>
    HomeStream(status, Stream.fromIterable(parts), () async {});

void main() {
  late FakeHomeHttp http;
  late HttpMailApi api;

  setUp(() {
    http = FakeHomeHttp();
    final store = MemorySecretStore()..values['kevin.signed_in'] = '1';
    final login = KevinLogin(http: http, authBase: 'https://kevin.example.com', store: store);
    http.on('/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 't1'}));
    api = HttpMailApi(base: 'https://mail.example.com', http: http, login: login);
  });

  test('every byte arrives as it was sent, also ones that are not text', () async {
    http.streamAnswers.add((_) => answer(200, [[0, 255, 128], [10, 13, 0]]));
    expect(await api.attachment('m/1', 'a 1'), [0, 255, 128, 10, 13, 0]);
    final asked = http.streams.single;
    expect(asked.url.toString(), 'https://mail.example.com/v1/messages/m%2F1/attachments/a%201');
    expect(asked.headers['Authorization'], 'Bearer t1');
  });

  test('a 401 renews the token once and asks again', () async {
    http.answers['/api/auth/refresh'] = [
      (_) => FakeHomeHttp.json(200, {'token': 't1'}),
      (_) => FakeHomeHttp.json(200, {'token': 't2'}),
    ];
    http.streamAnswers
      ..add((_) => answer(401, []))
      ..add((_) => answer(200, [utf8.encode('the file')]));
    expect(await api.attachment('m1', 'a1'), utf8.encode('the file'));
    expect(http.streams.last.headers['Authorization'], 'Bearer t2');
  });

  test('a file that is gone says so', () async {
    http.streamAnswers.add((_) => answer(404, []));
    await expectLater(api.attachment('m1', 'a1'), throwsA(isA<MailRefused>()));
  });

  test('a login check that is down says so, not that home is away', () async {
    const words = "Can't check your login right now. Try again in a minute.";
    final body = jsonEncode({'code': 'login_check_down', 'error': words});
    http.streamAnswers.add((_) => answer(503, [utf8.encode(body)]));
    await expectLater(
      api.attachment('m1', 'a1'),
      throwsA(isA<MailRefused>().having((e) => e.message, 'message', words)),
    );
  });

  for (final status in [400, 413, 422, 502]) {
    test("a $status shows the server's own words", () async {
      final body = jsonEncode({'code': 'refused', 'error': 'The mailbox did not give the file.'});
      http.streamAnswers.add((_) => answer(status, [utf8.encode(body)]));
      await expectLater(
        api.attachment('m1', 'a1'),
        throwsA(isA<MailRefused>()
            .having((e) => e.message, 'message', 'The mailbox did not give the file.')),
      );
    });
  }

  test('a call the server does not have yet says so', () async {
    http.streamAnswers.add((_) => answer(501, []));
    await expectLater(api.attachment('m1', 'a1'), throwsA(isA<NotBuiltYet>()));
  });

  test('a connection that breaks halfway gives no half file', () async {
    http.streamAnswers.add((_) {
      final body = StreamController<List<int>>()
        ..add([1, 2])
        ..addError(const NotHome());
      unawaited(body.close());
      return HomeStream(200, body.stream, () async {});
    });
    await expectLater(api.attachment('m1', 'a1'), throwsA(isA<NotHome>()));
  });
}
