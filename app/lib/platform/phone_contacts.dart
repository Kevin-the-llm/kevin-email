// The phone's own contacts, Google's included when the phone syncs them.
// They stay on the phone: only the To field's suggestions use them.
import 'package:flutter/services.dart';

import '../data/models.dart';
import 'channel.dart';

abstract class PhoneContacts {
  /// Everyone on the phone who has an email address. Asks for permission the
  /// first time. Empty when the person says no.
  Future<List<Address>> read();
}

/// Android's contacts (PhoneContacts.kt). The web app has none.
class AndroidPhoneContacts implements PhoneContacts {
  const AndroidPhoneContacts();

  @override
  Future<List<Address>> read() async {
    if (!onAndroid) return const [];
    try {
      final rows = await platformChannel.invokeListMethod<Map<Object?, Object?>>('phoneContacts');
      return [
        for (final row in rows ?? const <Map<Object?, Object?>>[])
          Address(name: row['name'] as String, email: row['email'] as String),
      ];
    } on PlatformException {
      return const [];
    } on MissingPluginException {
      return const [];
    }
  }
}

/// For the demo, whose mail is made up.
class NoPhoneContacts implements PhoneContacts {
  const NoPhoneContacts();

  @override
  Future<List<Address>> read() async => const [];
}

/// This build's way. The demo and tests put another one here.
PhoneContacts phoneContacts = const AndroidPhoneContacts();
