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

  test('the mail service comes from the server list', () {
    expect(listedMailAddress('{"version": 1, "mail": "https://post.example.com/"}'), 'https://post.example.com');
  });

  test('no safe mail address in the list means none, never a guess', () {
    expect(listedMailAddress('{"version": 1}'), isNull);
    expect(listedMailAddress('{"mail": "http://mail.example.com"}'), isNull);
    expect(listedMailAddress('{"mail": "https://mail.example.com@other.example"}'), isNull);
    expect(listedMailAddress('{"mail": 7}'), isNull);
    expect(listedMailAddress('<html>a web page</html>'), isNull);
    expect(listedMailAddress('[]'), isNull);
  });
}
