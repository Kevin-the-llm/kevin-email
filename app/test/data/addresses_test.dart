import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/addresses.dart';

void main() {
  test('kevinAddress makes typed addresses plain', () {
    expect(kevinAddress(' kevin.example.com '), 'https://kevin.example.com');
    expect(kevinAddress('https://https://kevin.example.com/'), 'https://kevin.example.com');
    expect(kevinAddress('https://kevin.example.com:443'), 'https://kevin.example.com:443');
  });

  test('goodServerAddress refuses unsafe ones', () {
    expect(goodServerAddress('https://kevin.example.com'), isTrue);
    expect(goodServerAddress('http://kevin.example.com'), isFalse);
    expect(goodServerAddress('https://kevin.example.com@evil.example'), isFalse);
    expect(goodServerAddress(kevinAddress('https//kevin.example.com')), isFalse);
    expect(goodServerAddress('https://kevin.example.com?x=1'), isFalse);
    expect(goodServerAddress('https://localhost'), isFalse);
  });

  test('siblings swap the first label', () {
    expect(mailAddress('https://kevin.example.com'), 'https://mail.example.com');

    expect(mailAddress('https://librechat.lan.example:8443'), 'https://mail.lan.example:8443');
  });
}
