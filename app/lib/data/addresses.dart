// The server's addresses. The person types Kevin's address once at sign-in
// ("kevin.example.com"); the mail service is found from it by swapping the
// first label of the host name ("kevin.example.com" -> "mail.example.com").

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

/// [kevinBase] with the first label of the host replaced by [label].
String siblingAddress(String kevinBase, String label) {
  final u = Uri.parse(kevinBase);
  final labels = u.host.split('.');
  labels[0] = label;
  return u.replace(host: labels.join('.'), path: '').toString();
}

/// The mail service: "kevin.example.com" -> "mail.example.com".
String mailAddress(String kevinBase) => siblingAddress(kevinBase, 'mail');

