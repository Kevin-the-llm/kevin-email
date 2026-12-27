// Who the To field suggests while the person types.
import 'models.dart';

/// The most suggestions shown at once.
const maxSuggestions = 6;

/// [mailed] (people the person has written to) and then [onPhone], each
/// address once. A contact without a name gets the one the phone has.
List<Address> mergeContacts(List<Address> mailed, List<Address> onPhone) {
  final merged = <String, Address>{};
  for (final contact in [...mailed, ...onPhone]) {
    final key = contact.email.toLowerCase();
    final known = merged[key];
    if (known == null) {
      merged[key] = contact;
    } else if (known.name.isEmpty) {
      merged[key] = Address(email: known.email, name: contact.name);
    }
  }
  return merged.values.toList();
}

/// The [contacts] that fit [typed], in the same order, without the people
/// who are recipients already.
List<Address> suggestContacts(List<Address> contacts, String typed, {required List<Address> chosen}) {
  final query = typed.trim().toLowerCase();
  if (query.isEmpty) return const [];
  final chosenEmails = {for (final address in chosen) address.email.toLowerCase()};
  final suggestions = <Address>[];
  for (final contact in contacts) {
    if (chosenEmails.contains(contact.email.toLowerCase())) continue;
    if (!_fits(contact, query)) continue;
    suggestions.add(contact);
    if (suggestions.length == maxSuggestions) break;
  }
  return suggestions;
}

/// True when the address starts with [query], or when every word of [query]
/// starts a word of the name or the address: "whit" and "da wh" both find
/// Dana Whitfield.
bool _fits(Address contact, String query) {
  final email = contact.email.toLowerCase();
  if (email.startsWith(query)) return true;
  final words = '${contact.name.toLowerCase()} $email'.split(_betweenWords);
  for (final queryWord in query.split(_spaces)) {
    if (!words.any((word) => word.startsWith(queryWord))) return false;
  }
  return true;
}

final _spaces = RegExp(r'\s+');
final _betweenWords = RegExp(r'''[\s@.,_+"'()-]+''');
