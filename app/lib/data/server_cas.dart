// What the app's connection to home trusts: the CA bundled in the build,
// the CA certificates installed on the phone (once the person turns that
// on), or the public CAs.
import 'dart:convert';

class ServerCas {
  const ServerCas({this.pems = const [], this.names = const [], this.bundled = false, this.phoneCas = false});

  /// The phone's installed CA certificates, as PEM. Empty while the switch is off.
  final List<String> pems;

  /// Each installed CA's subject, like CN=homeserver-internal-ca.
  final List<String> names;

  /// True when the build has its own CA, which always wins.
  final bool bundled;

  /// True when the person turned on "Trust certificates installed on this phone".
  final bool phoneCas;

  /// Reads the answer of the Android side (ServerCa.kt).
  static ServerCas fromMap(Map<Object?, Object?>? answer) {
    if (answer == null) return const ServerCas();
    final pems = <String>[];
    for (final pem in answer['pems'] as List? ?? const []) {
      if (pem is String) pems.add(pem);
    }
    final names = <String>[];
    for (final name in answer['names'] as List? ?? const []) {
      names.add('$name');
    }
    return ServerCas(pems: pems, names: names, phoneCas: answer['phoneCas'] == true);
  }

  /// The CAs to trust for [bundledCa], or null for the public CAs.
  /// A bundled CA wins; the phone's CAs count only while the switch is on.
  List<int>? trustedPem(List<int>? bundledCa) {
    if (bundledCa != null) return bundledCa;
    if (!phoneCas || pems.isEmpty) return null;
    return utf8.encode(pems.join());
  }
}

/// A CA certificate installed on the phone can't be used by the app's TLS,
/// so the switch stays off.
class PhoneCasRefused implements Exception {
  const PhoneCasRefused();
  @override
  String toString() => 'PhoneCasRefused';
}
