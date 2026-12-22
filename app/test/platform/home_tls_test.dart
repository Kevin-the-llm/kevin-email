// With a bundled CA, the app's connection trusts that CA and nothing else.
// A local TLS server proves it: signed by that CA, the call works; signed by
// any other CA, also one the system trusts, it is NotHome.
//
// The certificates are made for this test with the openssl command (no
// private key is ever committed: the secrets scan would flag it). Where
// openssl is missing the test is skipped.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/home_http_io.dart';
import 'package:kevinmail/data/server_cas.dart';

bool _openssl(List<String> args, Directory dir) =>
    Process.runSync('openssl', args, workingDirectory: dir.path).exitCode == 0;

/// A CA named [name] and a server certificate for 127.0.0.1 signed by it.
bool _makeCa(Directory dir, String name) {
  final ext = File('${dir.path}/$name.ext')
    ..writeAsStringSync('subjectAltName=IP:127.0.0.1\nbasicConstraints=CA:FALSE\n');
  return _openssl(['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes',
        '-keyout', '$name-ca.key', '-out', '$name-ca.crt', '-days', '2', '-subj', '/CN=$name-ca'], dir) &&
      _openssl(['req', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes',
        '-keyout', '$name.key', '-out', '$name.csr', '-subj', '/CN=127.0.0.1'], dir) &&
      _openssl(['x509', '-req', '-in', '$name.csr', '-CA', '$name-ca.crt', '-CAkey', '$name-ca.key',
        '-CAcreateserial', '-out', '$name.crt', '-days', '2', '-extfile', ext.path], dir);
}

Future<HttpServer> _serve(Directory dir, String name) async {
  final ctx = SecurityContext()
    ..useCertificateChain('${dir.path}/$name.crt')
    ..usePrivateKey('${dir.path}/$name.key');
  final server = await HttpServer.bindSecure(InternetAddress.loopbackIPv4, 0, ctx);
  server.listen((r) {
    if (r.uri.path == '/slow') return; // takes the request, never answers
    if (r.uri.path == '/length') {
      // Content-Length as sent, or -1 for a body in chunks.
      r.response
        ..write(r.contentLength)
        ..close();
      return;
    }
    if (r.uri.path == '/v1/events') {
      // An expired login: the live connection is refused with a body.
      r.response
        ..statusCode = 401
        ..write('{"error":"sign in again"}')
        ..close();
      return;
    }
    r.response
      ..headers.contentType = ContentType.json
      ..write('{"ok":true}')
      ..close();
  });
  return server;
}

void main() {
  late Directory dir;
  var ready = false;

  setUpAll(() {
    dir = Directory.systemTemp.createTempSync('kevinmail-tls');
    try {
      ready = _makeCa(dir, 'home') && _makeCa(dir, 'other');
    } on ProcessException {
      ready = false;
    }
  });

  tearDownAll(() => dir.deleteSync(recursive: true));

  test('trusts the bundled CA only', () async {
    if (!ready) {
      markTestSkipped('openssl is not here');
      return;
    }
    final homeCa = File('${dir.path}/home-ca.crt').readAsBytesSync();
    final http = IoHomeHttp(homeCa);
    final home = await _serve(dir, 'home');
    final other = await _serve(dir, 'other');
    try {
      final ok = await http.send('GET', Uri.parse('https://127.0.0.1:${home.port}/v1/health'));
      expect(ok.status, 200);
      await expectLater(
          http.send('GET', Uri.parse('https://127.0.0.1:${other.port}/v1/health')),
          throwsA(isA<UntrustedServer>()));
      // The request went out but no answer came: maybe acted on.
      await expectLater(
          http.send('POST', Uri.parse('https://127.0.0.1:${home.port}/slow'),
              body: '{}', timeout: const Duration(milliseconds: 300)),
          throwsA(isA<NoAnswer>()));
      // With no CA bundled, only public CAs are trusted: not this test server.
      await expectLater(
          IoHomeHttp(null).send('GET', Uri.parse('https://127.0.0.1:${home.port}/v1/health')),
          throwsA(isA<UntrustedServer>()));
      // Plain http is never used.
      await expectLater(http.send('GET', Uri.parse('http://127.0.0.1:${home.port}/')),
          throwsA(isA<NotHome>()));
    } finally {
      await home.close(force: true);
      await other.close(force: true);
    }
  });

  test('a body goes out with its length, not in chunks', () async {
    if (!ready) {
      markTestSkipped('openssl is not here');
      return;
    }
    final http = IoHomeHttp(File('${dir.path}/home-ca.crt').readAsBytesSync());
    final home = await _serve(dir, 'home');
    final url = Uri.parse('https://127.0.0.1:${home.port}/length');
    // Two bytes for the é: the length counts bytes, not letters.
    const body = '{"name":"é"}';
    try {
      final withBody = await http.send('POST', url, body: body);
      expect(withBody.body, '${utf8.encode(body).length}');
      final withoutBody = await http.send('POST', url);
      expect(withoutBody.body, '0');
    } finally {
      await home.close(force: true);
    }
  });

  test('a refused live connection closes without reading its body', () async {
    if (!ready) {
      markTestSkipped('openssl is not here');
      return;
    }
    final http = IoHomeHttp(File('${dir.path}/home-ca.crt').readAsBytesSync());
    final home = await _serve(dir, 'home');
    try {
      final refused = await http.stream(Uri.parse('https://127.0.0.1:${home.port}/v1/events'));
      expect(refused.status, 401);
      // The live connection closes a 401 before it renews the login. If
      // closing waited for a reader, it never renewed or connected again.
      await refused.cancel().timeout(const Duration(seconds: 2));
    } finally {
      await home.close(force: true);
    }
  });

  test('trusts the phone CAs only, once the switch is on', () async {
    if (!ready) {
      markTestSkipped('openssl is not here');
      return;
    }
    final homeCaPem = File('${dir.path}/home-ca.crt').readAsStringSync();
    final switchedOn = ServerCas(phoneCas: true, pems: [homeCaPem], names: const ['CN=home-ca']);
    final http = IoHomeHttp(switchedOn.trustedPem(null));
    final home = await _serve(dir, 'home');
    final other = await _serve(dir, 'other');
    try {
      final ok = await http.send('GET', Uri.parse('https://127.0.0.1:${home.port}/v1/health'));
      expect(ok.status, 200);
      await expectLater(
          http.send('GET', Uri.parse('https://127.0.0.1:${other.port}/v1/health')),
          throwsA(isA<UntrustedServer>()));
      await expectLater(http.stream(Uri.parse('https://127.0.0.1:${other.port}/v1/events')),
          throwsA(isA<UntrustedServer>()));
      // A port that isn't TLS is not a certificate problem.
      final plain = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      plain.listen((r) => r.response.close());
      try {
        await expectLater(
            http.send('GET', Uri.parse('https://127.0.0.1:${plain.port}/v1/health')),
            throwsA(isA<NotHome>().having((e) => e is UntrustedServer, 'UntrustedServer', isFalse)));
      } finally {
        await plain.close(force: true);
      }
    } finally {
      await home.close(force: true);
      await other.close(force: true);
    }
  });
}
