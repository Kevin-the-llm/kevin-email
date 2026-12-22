import 'dart:async';
import 'dart:typed_data';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/secret_store.dart';
import 'package:kevinmail/data/server_cas.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/platform/home.dart';
import 'package:kevinmail/platform/notifier.dart';

import '../data/fake_home_http.dart';

class _NeverAnswers implements MailNotifier {
  int cancelledAll = 0;

  @override
  Future<bool> ask() => Completer<bool>().future; // the dialog is never answered
  @override
  Future<void> cancel(String threadId) async {}
  @override
  Future<void> cancelAll() async => cancelledAll++;
  @override
  Future<void> show({
    required String threadId,
    required String title,
    required String text,
    Uint8List? logo,
    String? letter,
    List<String> actions = allActions,
    bool quiet = false,
  }) async {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final android = <String>[];
  setUp(() => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
      .setMockMethodCallHandler(platformChannel, (call) async {
    android.add(call.method);
    return null;
  }));

  test('a login that runs out in the background ends everything here', () async {
    final http = FakeHomeHttp();
    final box = MemorySealedBox();
    final store = MemorySecretStore();
    final home = Home.over(
        http: http,
        store: store,
        box: box,
        notifier: _NeverAnswers(),
        kevinBase: 'https://kevin.example.com',
        mailBase: 'https://post.example.com');
    http.on('/.well-known/kevin', (_) => FakeHomeHttp.json(200, {'version': 1, 'mail': 'https://post.example.com'}));
    http.on('/api/auth/login', (_) => FakeHomeHttp.json(200, {'token': 't1'}, cookies: {'refreshToken': 'r1'}));
    http.on('/v1/threads', (_) => HomeResponse(200, File('../shared/api/examples/ThreadPage.json').readAsStringSync()));
    final live = StreamController<List<int>>();
    http.streamAnswers.add((_) => HomeStream(200, live.stream, () async => live.close()));

    // Sign-in finishes although the permission question is never answered.
    await home.signIn(address: 'kevin.example.com', email: 'a@b.c', password: 'pw')
        .timeout(const Duration(seconds: 2));
    expect(home.signedIn.value, isTrue);
    expect(home.watch!.running, isTrue);
    await home.api!.threads(MailView.forYou);
    expect(box.files, isNotEmpty);
    expect(http.sent.last.url.host, 'post.example.com', reason: 'mail goes to the listed server, not a guessed one');
    expect(store.values['mail.address'], 'https://post.example.com');

    // The server now refuses the login: the stream drops, renewal says no.
    http.on('/api/auth/refresh', (_) => FakeHomeHttp.json(401, {}));
    http.streamAnswers
      ..clear()
      ..add((_) => HomeStream(401, const Stream.empty(), () async {}));
    await live.close();
    await Future<void>.delayed(const Duration(seconds: 2));

    expect(home.signedIn.value, isFalse);
    expect(box.files, isEmpty, reason: 'the cache goes with the login');
    expect(await home.api!.cache!.threadCount(), 0);
    expect(store.values.containsKey('kevin.refresh'), isFalse);
    expect(jsonEncode(store.values), isNot(contains('r1')));
    expect(android, containsAllInOrder(['backgroundOn', 'backgroundOff']),
        reason: 'the background service and its "on" setting go too');
  });

  test('signing out clears this phone, also away from home', () async {
    final http = FakeHomeHttp();
    final box = MemorySealedBox();
    final store = MemorySecretStore();
    final notifier = _NeverAnswers();
    final home = Home.over(
        http: http,
        store: store,
        box: box,
        notifier: notifier,
        kevinBase: 'https://kevin.example.com',
        mailBase: 'https://post.example.com');
    http.on('/.well-known/kevin', (_) => FakeHomeHttp.json(200, {'version': 1, 'mail': 'https://post.example.com'}));
    http.on('/api/auth/login', (_) => FakeHomeHttp.json(200, {'token': 't1'}, cookies: {'refreshToken': 'r1'}));
    http.on('/v1/threads', (_) => HomeResponse(200, File('../shared/api/examples/ThreadPage.json').readAsStringSync()));
    final live = StreamController<List<int>>();
    http.streamAnswers.add((_) => HomeStream(200, live.stream, () async => live.close()));
    await home.signIn(address: 'kevin.example.com', email: 'a@b.c', password: 'pw');
    await home.api!.threads(MailView.forYou);
    expect(box.files, isNotEmpty);
    final watchBefore = home.watch!;
    android.clear();

    http.down = true;
    await home.signOut();

    expect(home.signedIn.value, isFalse);
    expect(box.files, isEmpty);
    expect(store.values.containsKey('kevin.refresh'), isFalse);
    expect(store.values.containsKey('kevin.signed_in'), isFalse);
    expect(watchBefore.running, isFalse);
    expect(notifier.cancelledAll, 1, reason: 'a notification shows words of a mail');
    expect(android, contains('backgroundOff'));
  });

  test('the notification choice reaches the watch and stays on the phone', () async {
    final store = MemorySecretStore();
    final home = Home.over(
        http: FakeHomeHttp(),
        store: store,
        box: MemorySealedBox(),
        notifier: _NeverAnswers(),
        kevinBase: 'https://kevin.example.com',
        mailBase: 'https://post.example.com');
    expect(home.watch!.onlyNeedsYou, isFalse, reason: 'every new Inbox mail rings by default');

    home.onlyNeedsYou.value = true;
    await Future<void>.delayed(Duration.zero);
    expect(home.watch!.onlyNeedsYou, isTrue);
    expect(store.values['notify.only_needs_you'], 'true');

    home.onlyNeedsYou.value = false;
    await Future<void>.delayed(Duration.zero);
    expect(home.watch!.onlyNeedsYou, isFalse);
    expect(store.values.containsKey('notify.only_needs_you'), isFalse);
  });

  test('a phone CA that TLS refuses leaves the switch off and the connection as it was', () async {
    final switchCalls = <bool>[];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(platformChannel, (call) async {
      if (call.method != 'usePhoneCas') return null;
      final on = (call.arguments as Map)['on'] == true;
      switchCalls.add(on);
      return {
        'phoneCas': on,
        'pems': on ? ['-----BEGIN CERTIFICATE-----\nbroken\n-----END CERTIFICATE-----\n'] : [],
        'names': on ? ['CN=broken'] : [],
      };
    });
    final http = FakeHomeHttp();
    final home = Home.over(
        http: http,
        store: MemorySecretStore(),
        box: MemorySealedBox(),
        notifier: _NeverAnswers(),
        kevinBase: 'https://kevin.home',
        mailBase: 'https://mail.home');
    await expectLater(home.usePhoneCas(true), throwsA(isA<PhoneCasRefused>()));
    expect(switchCalls, [true, false]);
    expect(home.cas.phoneCas, isFalse);
    expect(home.http, same(http));
  });
}
