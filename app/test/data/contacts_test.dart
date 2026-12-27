// Which contacts fit the letters typed under To.
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/contacts.dart';
import 'package:kevinmail/data/models.dart';

const dana = Address(name: 'Dana Whitfield', email: 'dana@example.com');
const daniel = Address(name: 'Daniel Reyes', email: 'reyes.d@example.org');
const sam = Address(email: 'sam_okafor@example.com');

void main() {
  List<String> found(String typed, {List<Address> chosen = const []}) => [
    for (final contact in suggestContacts(const [dana, daniel, sam], typed, chosen: chosen)) contact.email,
  ];

  test('each letter narrows the list', () {
    expect(found('d'), [dana.email, daniel.email]);
    expect(found('dan'), [dana.email, daniel.email]);
    expect(found('dana'), [dana.email]);
    expect(found('danax'), isEmpty);
    expect(found(' '), isEmpty);
  });

  test('last names, several words, and parts of the address fit too', () {
    expect(found('WHIT'), [dana.email]);
    expect(found('da wh'), [dana.email]);
    expect(found('okaf'), [sam.email]);
    expect(found('reyes.d@ex'), [daniel.email]);
    // Only the start of a word counts.
    expect(found('field'), isEmpty);
  });

  test('a recipient is not suggested again', () {
    expect(found('dan', chosen: const [Address(email: 'Dana@Example.com')]), [daniel.email]);
  });

  test('at most six are shown', () {
    final many = [for (var number = 0; number < 20; number++) Address(email: 'pat$number@example.com')];
    expect(suggestContacts(many, 'pat', chosen: const []), many.take(maxSuggestions));
  });

  test('people written to come first, and the phone fills in a missing name', () {
    const samOnPhone = Address(name: 'Sam Okafor', email: 'Sam_Okafor@example.com');
    const danaOnPhone = Address(name: 'Dee', email: 'dana@example.com');
    final merged = mergeContacts(const [sam, dana], const [daniel, danaOnPhone, samOnPhone]);
    expect(merged.map((contact) => (contact.name, contact.email)), [
      ('Sam Okafor', 'sam_okafor@example.com'),
      ('Dana Whitfield', 'dana@example.com'),
      ('Daniel Reyes', 'reyes.d@example.org'),
    ]);
  });
}
