import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/server_cas.dart';

const _pem = '-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n';

void main() {
  test('reads the Android answer', () {
    final cas = ServerCas.fromMap({
      'phoneCas': true,
      'pems': [_pem, 7],
      'names': ['CN=homeserver-internal-ca'],
    });
    expect(cas.phoneCas, isTrue);
    expect(cas.pems, [_pem]);
    expect(cas.names, ['CN=homeserver-internal-ca']);
    expect(cas.bundled, isFalse);
    expect(ServerCas.fromMap(null).phoneCas, isFalse);
  });

  test('a bundled CA wins over the phone CAs', () {
    final bundled = utf8.encode('bundled');
    const cas = ServerCas(phoneCas: true, pems: [_pem]);
    expect(cas.trustedPem(bundled), bundled);
  });

  test('the phone CAs count only while the switch is on', () {
    expect(const ServerCas(phoneCas: true, pems: [_pem]).trustedPem(null), utf8.encode(_pem));
    expect(const ServerCas(phoneCas: false, pems: [_pem]).trustedPem(null), isNull);
    // On with nothing installed: the public CAs, not an empty trust list.
    expect(const ServerCas(phoneCas: true).trustedPem(null), isNull);
  });
}
