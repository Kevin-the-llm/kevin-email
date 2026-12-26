// A login that belongs to another Kevin app on this phone. That app lends short
// tokens and is the only one that renews, so all that is kept here is which
// login it was.
import 'package:kevin_shared_login/kevin_shared_login.dart';

import 'home_http.dart';
import 'login.dart';
import 'mail_api.dart';
import 'secret_store.dart';

class BorrowedLogin implements Login {
  BorrowedLogin({required this.sharedLogin, required this.store});

  final SharedLogin sharedLogin;
  final SecretStore store;

  static const _loginIdKey = 'borrowed.login_id';

  String? _token;

  /// The last token that the mail service refused. The lender then gets a new one.
  String? _refusedToken;

  /// Uses [lent] from now on.
  Future<void> keep(LentLogin lent) async {
    _token = lent.accessToken;
    await store.write(_loginIdKey, lent.loginId);
  }

  @override
  Future<bool> hasLogin() async => await store.read(_loginIdKey) != null;

  @override
  Future<String> token() async => _token ?? await renew();

  @override
  void tokenRefused(String token) {
    _refusedToken = token;
    if (_token == token) _token = null;
  }

  @override
  Future<String> renew() async {
    final answer = await sharedLogin.borrow(refusedToken: _refusedToken);
    if (answer.status == BorrowStatus.notHome || answer.status == BorrowStatus.tryAgain) {
      throw const NotHome();
    }
    final lent = answer.login;
    // Another login can be another person, who must not see this copy. The app
    // then borrows again from the start, with an empty copy.
    if (lent == null || lent.loginId != await store.read(_loginIdKey)) {
      await forget();
      throw const SignInAgain();
    }
    _token = lent.accessToken;
    return lent.accessToken;
  }

  /// The lender ends the login at the server.
  @override
  Future<void> signOut() => forget();

  @override
  Future<void> forget() async {
    _token = null;
    _refusedToken = null;
    await store.write(_loginIdKey, null);
  }
}
