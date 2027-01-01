// Android (and tests): dart:io, with the server's own CA as the only trusted
// root when the build bundles one, else the phone's public CAs.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'home_http.dart';

HomeHttp createHomeHttp(List<int>? serverCaPem) => IoHomeHttp(serverCaPem);

/// LibreChat refuses clients whose User-Agent is not a browser's
/// (kevin-texts' kevin_api.dart). The mail service does not care.
const _userAgent =
    'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/130.0.0.0 Mobile Safari/537.36';

/// A connection that trusts [serverCaPem] and nothing else when it is given.
/// Without it, the connection trusts the usual public CAs.
HttpClient homeHttpClient(List<int>? serverCaPem) {
  final usesOwnCa = serverCaPem != null;
  final ctx = SecurityContext(withTrustedRoots: !usesOwnCa);
  if (usesOwnCa) ctx.setTrustedCertificatesBytes(serverCaPem);
  return HttpClient(context: ctx)
    ..connectionTimeout = const Duration(seconds: 8)
    ..idleTimeout = const Duration(seconds: 30)
    // Never a proxy from the environment: home is reached directly.
    ..findProxy = (_) => 'DIRECT';
}

/// UntrustedServer when the server's certificate is not trusted. Any other
/// handshake failure (a dropped connection, a port that isn't TLS) is NotHome.
NotHome _handshakeFailure(HandshakeException error) {
  final osMessage = error.osError?.message ?? '';
  if (osMessage.contains('CERTIFICATE_VERIFY_FAILED')) return const UntrustedServer();
  return const NotHome();
}

class IoHomeHttp implements HomeHttp {
  IoHomeHttp(List<int>? serverCaPem, {HttpClient? client})
      : _http = client ?? homeHttpClient(serverCaPem);
  final HttpClient _http;

  @override
  bool get platformCookies => false;

  Future<HttpClientRequest> _open(
      String method, Uri url, Map<String, String> headers) async {
    if (url.scheme != 'https') throw const NotHome();
    final req = await _http.openUrl(method, url);
    req.followRedirects = false;
    req.headers.set(HttpHeaders.userAgentHeader, _userAgent);
    headers.forEach(req.headers.set);
    return req;
  }

  @override
  Future<HomeResponse> send(
    String method,
    Uri url, {
    Map<String, String> headers = const {},
    String? body,
    Uint8List? file,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    HttpClientRequest req;
    try {
      // Connects and checks the certificate; nothing is sent yet.
      req = await _open(method, url, headers).timeout(timeout);
    } on HandshakeException catch (error) {
      throw _handshakeFailure(error);
    } on IOException {
      throw const NotHome();
    } on TimeoutException {
      throw const NotHome();
    }
    // From here the request may have reached the server.
    try {
      final bytes = body == null ? file : utf8.encode(body);
      if (bytes != null) {
        req.headers.contentType = body == null ? ContentType.binary : ContentType.json;
        // Without a length, Dart sends the body in chunks, which the mail
        // service refuses.
        req.contentLength = bytes.length;
        req.add(bytes);
      }
      final res = await req.close().timeout(timeout);
      final text = await utf8.decodeStream(res).timeout(timeout);
      return HomeResponse(res.statusCode, text, cookies: {
        for (final c in res.cookies)
          if (c.value.isNotEmpty) c.name: c.value,
      });
    } on HandshakeException catch (error) {
      // The handshake failed, so nothing was sent.
      throw _handshakeFailure(error);
    } on IOException {
      // openUrl above already connected (and checked the certificate), so
      // a break now is after the request may have gone out.
      throw const NoAnswer();
    } on TimeoutException {
      throw const NoAnswer();
    }
  }

  @override
  Future<HomeStream> stream(Uri url,
      {Map<String, String> headers = const {}}) async {
    try {
      final req = await _open('GET', url, headers);
      final res = await req.close().timeout(const Duration(seconds: 30));
      final ctrl = StreamController<List<int>>();
      late final StreamSubscription<List<int>> sub;
      sub = res.listen(ctrl.add,
          onError: (Object e) {
            ctrl.addError(const NotHome());
            ctrl.close();
          },
          onDone: ctrl.close,
          cancelOnError: true);
      return HomeStream(res.statusCode, ctrl.stream, () async {
        await sub.cancel();
        // Not awaited: close() waits until a reader takes the end, and no
        // one reads a refused (401) body, so it would wait forever.
        unawaited(ctrl.close());
      });
    } on HandshakeException catch (error) {
      throw _handshakeFailure(error);
    } on IOException {
      throw const NotHome();
    } on TimeoutException {
      throw const NotHome();
    }
  }
}
