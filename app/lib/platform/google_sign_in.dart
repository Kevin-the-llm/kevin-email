// Google's sign-in on the phone, which lends the server a one-time code.
import 'package:flutter/services.dart';

import 'channel.dart';

/// Google's sign-in can't be used on this phone, or it failed.
class GoogleSignInFailed implements Exception {
  const GoogleSignInFailed();
}

abstract class GoogleSignIn {
  /// Whether this build can sign in at Google.
  bool get isOffered;

  /// Asks the person for their mail at Google, and returns a one-time code that
  /// only the server with [clientId] can use. Null when they say no. Throws
  /// [GoogleSignInFailed].
  Future<String?> askForCode(String clientId);
}

/// Android's own sign-in (GoogleSignIn.kt). The web app has none.
class AndroidGoogleSignIn implements GoogleSignIn {
  const AndroidGoogleSignIn();

  @override
  bool get isOffered => onAndroid;

  @override
  Future<String?> askForCode(String clientId) async {
    try {
      return await platformChannel.invokeMethod<String>('askGoogleForCode', {'clientId': clientId});
    } on PlatformException {
      throw const GoogleSignInFailed();
    }
  }
}

/// This build's way. Tests put another one here.
GoogleSignIn googleSignIn = const AndroidGoogleSignIn();
