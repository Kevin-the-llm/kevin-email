// What a call home needs from a login. It is this app's own (KevinLogin), or
// borrowed from another Kevin app on the phone (BorrowedLogin).

abstract class Login {
  /// The token to send with a call. Gets a new one when there is none.
  Future<String> token();

  /// Drops a token that the mail service refused, so the next call gets a new
  /// one.
  void tokenRefused(String token);

  /// Gets a new token. Throws SignInAgain or NotHome.
  Future<String> renew();

  /// True when a login is kept from before. It may still have expired.
  Future<bool> hasLogin();

  /// Signs out this app.
  Future<void> signOut();

  /// Forgets the login on this device.
  Future<void> forget();
}
