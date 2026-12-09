// The server's addresses. The person types Kevin's address once at sign-in
// ("kevin.example.com"). Kevin's server lists where the mail service is, at
// /.well-known/kevin, and the app uses that. It never guesses a host name.
import 'dart:convert';

/// Kevin's address as the person typed it, made plain: no "://" gets
/// "https://", and a doubled "https://https://" loses one. A typo like
/// "https//kevin.example.com" then has a host with no dot, and
/// [goodServerAddress] refuses it.
String kevinAddress(String typed) {
  var address = typed.trim();
  while (address.toLowerCase().startsWith('https://https://')) {
    address = address.substring('https://'.length);
  }
  if (!address.contains('://')) address = 'https://$address';
  return address.replaceAll(RegExp(r'/+$'), '');
}

/// True if [address] is a safe server address: https only, with a host
/// that has a dot in it, and no user part, query or fragment
/// ("kevin.example.com@other.example" would send the password to other.example).
bool goodServerAddress(String address) {
  final u = Uri.tryParse(address.trim());
  if (u == null || u.scheme != 'https') return false;
  final named = u.host.contains('.') && !u.host.endsWith('.');
  final plain = u.userInfo.isEmpty && !u.hasQuery && !u.hasFragment;
  return named && plain && !u.path.startsWith('//');
}

/// Where Kevin's server lists its other servers. No login is needed.
const serverListPath = '/.well-known/kevin';

/// The mail service's address from the body of Kevin's server list, or null
/// if the list names none. Only a safe https address counts, because the
/// login is sent there.
String? listedMailAddress(String serverListBody) {
  Object? serverList;
  try {
    serverList = jsonDecode(serverListBody);
  } on FormatException {
    return null;
  }
  if (serverList is! Map) return null;
  final address = serverList['mail'];
  if (address is! String || !goodServerAddress(address)) return null;
  return address.trim().replaceAll(RegExp(r'/+$'), '');
}

