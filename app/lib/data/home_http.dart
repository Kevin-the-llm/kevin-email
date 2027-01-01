// The app's only way to the home server. Two builds:
//
//  * Android (dart:io): a connection that trusts the server's own CA and
//    NOTHING else when the build bundles one (assets/server_ca.crt) or the
//    person trusts the phone's installed CAs (server_cas.dart), else the
//    public CAs. With Flutter 3.50 or newer, Dart's own
//    TLS (BoringSSL) offers the post-quantum X25519MLKEM768 key exchange
//    first, so the app needs no other TLS library (lib/platform/PQ-TLS.md).
//  * Web: the browser's fetch. The browser does TLS (also post-quantum) and
//    the device must trust the server's certificate, like any other page.
//
// Errors carry no server words: a refused connection and a timeout are
// [NotHome], and a wrong certificate is [UntrustedServer], also a NotHome.
import 'dart:async';
import 'dart:typed_data';

import 'home_http_io.dart' if (dart.library.js_interop) 'home_http_web.dart'
    as impl;

/// The home server can't be reached: away from home with no VPN, the
/// server is down, or the certificate is not trusted.
class NotHome implements Exception {
  const NotHome();
  @override
  String toString() => 'NotHome';
}

/// The server answered with a certificate the app does not trust, like one
/// signed by the home's own CA before the app trusts it. A NotHome, so
/// callers that don't care treat it the same.
class UntrustedServer extends NotHome {
  const UntrustedServer();
  @override
  String toString() => 'UntrustedServer';
}

/// The request went out but no answer came (a timeout, or the connection
/// broke while waiting). The server may have acted on it. A NotHome, so
/// callers that don't care treat it the same.
class NoAnswer extends NotHome {
  const NoAnswer();
  @override
  String toString() => 'NoAnswer';
}

class HomeResponse {
  const HomeResponse(this.status, this.body, {this.cookies = const {}});
  final int status;
  final String body;

  /// Set-Cookie values by name. Empty on the web, where the browser keeps
  /// cookies itself and the app never sees them.
  final Map<String, String> cookies;
}

/// An open streamed response (server-sent events). [cancel] closes it.
class HomeStream {
  HomeStream(this.status, this.body, this.cancel);
  final int status;
  final Stream<List<int>> body;
  final Future<void> Function() cancel;
}

abstract class HomeHttp {
  /// One request. [body] is sent as JSON when it is not null, else [file] as
  /// plain bytes.
  Future<HomeResponse> send(
    String method,
    Uri url, {
    Map<String, String> headers = const {},
    String? body,
    Uint8List? file,
    Duration timeout = const Duration(seconds: 30),
  });

  /// A long GET whose body is read as it comes.
  Future<HomeStream> stream(Uri url, {Map<String, String> headers = const {}});

  /// True when cookies are kept by the platform (the browser), so the app
  /// must not send or keep them itself.
  bool get platformCookies;

  /// The connection for this build. [serverCaPem] is the server's own CA
  /// (Android), or null for the public CAs.
  static HomeHttp create({List<int>? serverCaPem}) =>
      impl.createHomeHttp(serverCaPem);
}
