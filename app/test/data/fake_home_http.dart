// A stand-in for the home server: records each request and answers from a
// list of handlers.
import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:kevinmail/data/home_http.dart';

class Sent {
  Sent(this.method, this.url, this.headers, this.body, {this.file});
  final String method;
  final Uri url;
  final Map<String, String> headers;
  final String? body;
  final Uint8List? file;
  Map<String, dynamic> get json => jsonDecode(body!) as Map<String, dynamic>;
}

typedef Answer = FutureOr<HomeResponse> Function(Sent req);

class FakeHomeHttp implements HomeHttp {
  FakeHomeHttp({this.platformCookies = false});

  @override
  final bool platformCookies;

  final sent = <Sent>[];
  final streams = <Sent>[];

  /// path -> answers, used in order; the last one repeats.
  final answers = <String, List<Answer>>{};
  final streamAnswers = <FutureOr<HomeStream> Function(Sent)>[];

  void on(String path, Answer a) => (answers[path] ??= []).add(a);

  static HomeResponse json(int status, Object body, {Map<String, String> cookies = const {}}) =>
      HomeResponse(status, jsonEncode(body), cookies: cookies);

  bool down = false;

  @override
  Future<HomeResponse> send(String method, Uri url,
      {Map<String, String> headers = const {}, String? body, Uint8List? file, Duration timeout = const Duration(seconds: 30)}) async {
    final req = Sent(method, url, Map.of(headers), body, file: file);
    sent.add(req);
    if (down) throw const NotHome();
    final list = answers[url.path];
    if (list == null || list.isEmpty) return json(404, {'error': 'no such thing'});
    final a = list.length > 1 ? list.removeAt(0) : list.first;
    return a(req);
  }

  @override
  Future<HomeStream> stream(Uri url, {Map<String, String> headers = const {}}) async {
    final req = Sent('GET', url, Map.of(headers), null);
    streams.add(req);
    if (down || streamAnswers.isEmpty) throw const NotHome();
    final a = streamAnswers.length > 1 ? streamAnswers.removeAt(0) : streamAnswers.first;
    return a(req);
  }
}

/// A login that always has [token].
const loginOk = {'token': 't1'};
