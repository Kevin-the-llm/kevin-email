// Sending home a file to attach.
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/http_mail_api.dart';
import 'package:kevinmail/data/kevin_login.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/secret_store.dart';

import 'fake_home_http.dart';

void main() {
  late FakeHomeHttp http;
  late HttpMailApi api;
  final photo = Uint8List.fromList([0, 255, 128]);

  setUp(() {
    http = FakeHomeHttp();
    final store = MemorySecretStore()..values['kevin.signed_in'] = '1';
    final login = KevinLogin(http: http, authBase: 'https://kevin.example.com', store: store);
    http.on('/api/auth/refresh', (_) => FakeHomeHttp.json(200, {'token': 't1'}));
    api = HttpMailApi(base: 'https://mail.example.com', http: http, login: login);
  });

  test('a file goes home as plain bytes under its own name', () async {
    http.on('/v1/uploads', (_) => FakeHomeHttp.json(201, {'id': 'up_1', 'filename': 'a & b.jpg', 'size': 3}));
    expect(await api.upload('a & b.jpg', photo), 'up_1');
    final sent = http.sent.last;
    expect((sent.method, sent.url.queryParameters['filename']), ('POST', 'a & b.jpg'));
    expect((sent.file, sent.body), (photo, null));
  });

  test("a refused file gives the server's words", () async {
    http.on('/v1/uploads', (_) => FakeHomeHttp.json(413, {'error': 'too large'}));
    await expectLater(api.upload('a.jpg', photo), throwsA(isA<MailRefused>()));
  });
}
