// The web build: the browser's fetch. The browser does TLS (post-quantum in
// current Chrome and Firefox) and keeps cookies; the app never sees them.
//
// The web app is served from the mail host itself, so the mail service is the
// same origin. Kevin's login (LibreChat) is reached through the same origin
// too, at /kevin/api/auth/ (the ingress), so the login cookie stays an
// httpOnly cookie of the mail host that no script can read.
import 'dart:async';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

import 'home_http.dart';

HomeHttp createHomeHttp(List<int>? serverCaPem) => WebHomeHttp();

class WebHomeHttp implements HomeHttp {
  @override
  bool get platformCookies => true;

  web.RequestInit _init(String method, Map<String, String> headers,
      web.AbortController abort, {String? body, Uint8List? file}) {
    final h = web.Headers();
    headers.forEach((k, v) => h.set(k, v));
    if (body != null) {
      h.set('Content-Type', 'application/json');
    } else if (file != null) {
      h.set('Content-Type', 'application/octet-stream');
    }
    return web.RequestInit(
      method: method,
      headers: h,
      body: body?.toJS ?? file?.toJS,
      // Same origin only: cookies go to the mail host and nowhere else.
      credentials: 'same-origin',
      redirect: 'error',
      signal: abort.signal,
    );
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
    final abort = web.AbortController();
    var timedOut = false;
    final timer = Timer(timeout, () {
      timedOut = true;
      abort.abort();
    });
    try {
      final res = await web.window
          .fetch(url.toString().toJS, _init(method, headers, abort, body: body, file: file))
          .toDart;
      final text = (await res.text().toDart).toDart;
      return HomeResponse(res.status, text);
    } catch (_) {
      // Waited too long: the server may have acted on it. Anything else is
      // a network error or a refused certificate.
      if (timedOut) throw const NoAnswer();
      throw const NotHome();
    } finally {
      timer.cancel();
    }
  }

  @override
  Future<HomeStream> stream(Uri url,
      {Map<String, String> headers = const {}}) async {
    final abort = web.AbortController();
    // A server that takes the connection but sends no headers would leave
    // fetch waiting forever (the 70 s silence check starts only with the
    // body), so give up after 30 s, as the Android build does.
    final timer = Timer(const Duration(seconds: 30), () => abort.abort());
    final web.Response res;
    try {
      res = await web.window
          .fetch(url.toString().toJS, _init('GET', headers, abort))
          .toDart;
    } catch (_) {
      throw const NotHome();
    } finally {
      timer.cancel();
    }
    final body = res.body;
    if (body == null) return HomeStream(res.status, const Stream.empty(), () async {});
    final reader = body.getReader() as web.ReadableStreamDefaultReader;
    final ctrl = StreamController<List<int>>();
    var stopped = false;
    Future<void> pump() async {
      try {
        while (!stopped) {
          final chunk = await reader.read().toDart;
          if (chunk.done) break;
          final value = chunk.value;
          if (value != null) {
            ctrl.add((value as JSUint8Array).toDart);
          }
        }
      } catch (_) {
        if (!stopped) ctrl.addError(const NotHome());
      }
      await ctrl.close();
    }

    unawaited(pump());
    return HomeStream(res.status, ctrl.stream, () async {
      stopped = true;
      abort.abort();
    });
  }
}
