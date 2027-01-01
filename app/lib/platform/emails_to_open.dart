// Emails that something outside the app's own screens asks for: a link in a
// task of Kevin Tasks, or a tap on a notification.
import 'background.dart';

/// The email that [address] names, like https://mail.example.com/#/email/m_12ab.
/// The server writes these (link_to in kevin_tasks.py).
String? messageIdIn(Uri address) {
  final match = RegExp(r'^/email/(m_\w+)$').firstMatch(address.fragment);
  return match?[1];
}

/// Each one is the id of a thread, or of a message in it.
abstract class EmailsToOpen {
  /// The ones that come while the screens are listening.
  Stream<String> get arrived;

  /// The one that came before that, once. Null when there is none.
  Future<String?> take();
}

/// Android brings both kinds (MainActivity.kt).
class AndroidEmailsToOpen implements EmailsToOpen {
  const AndroidEmailsToOpen();

  @override
  Stream<String> get arrived => Background.instance.openThread;

  @override
  Future<String?> take() => Background.instance.takeOpenThread();
}

/// The website opens the email in its own address. A link always opens a new
/// tab, so none comes later.
class AddressEmailsToOpen implements EmailsToOpen {
  AddressEmailsToOpen(Uri address) : _waiting = messageIdIn(address);

  String? _waiting;

  @override
  Stream<String> get arrived => const Stream.empty();

  @override
  Future<String?> take() async {
    final id = _waiting;
    _waiting = null;
    return id;
  }
}

/// This build's way, set in main(). Tests put another one here.
EmailsToOpen emailsToOpen = AddressEmailsToOpen(Uri());
