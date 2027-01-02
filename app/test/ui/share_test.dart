// Sharing from another app into a new email.
import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/platform/shared_items.dart';
import 'package:kevinmail/ui/outgoing_files.dart';

import 'helpers.dart';

/// Plays Android's side: holds one item until it is taken.
class _FakeSharedItems implements SharedItems {
  final _arrivals = StreamController<void>.broadcast(sync: true);
  SharedItem? _waiting;
  final endings = <String>[];

  /// The bytes of each file, by uri. One that is missing can't be read.
  final bytes = <String, Uint8List>{};

  /// Holds back [read] until it completes.
  Completer<void>? hold;

  void share(SharedItem item) {
    _waiting = item;
    _arrivals.add(null);
  }

  @override
  Stream<void> get arrived => _arrivals.stream;

  @override
  Future<SharedItem?> take() async {
    final item = _waiting;
    _waiting = null;
    return item;
  }

  @override
  Future<Uint8List?> read(SharedFile file, {required int maxBytes}) async {
    await hold?.future;
    final content = bytes[file.uri];
    if (content == null) throw StateError('gone');
    return content.length > maxBytes ? null : content;
  }

  @override
  Future<void> finish(String words) async => endings.add(words);
}

const photo = SharedFile(uri: 'content://photos/1', name: 'cat.jpg', size: 2048);
const note = SharedFile(uri: 'content://files/2', name: 'note.pdf');

void main() {
  late _FakeSharedItems shared;

  setUp(() {
    shared = _FakeSharedItems();
    shared.bytes[photo.uri] = Uint8List(2048);
    shared.bytes[note.uri] = Uint8List(10);
    sharedItems = shared;
  });
  tearDown(() => sharedItems = const AndroidSharedItems());

  Future<void> share(WidgetTester tester, SharedItem item) async {
    shared.share(item);
    await tester.pumpAndSettle();
  }

  Future<void> sendToPat(WidgetTester tester) async {
    await tester.enterText(find.widgetWithText(TextField, 'Add someone'), 'pat@example.com');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
  }

  for (final size in [phone, desktop]) {
    testWidgets('shared text fills in a new email, and sending it goes back, $size', (tester) async {
      final api = await pumpApp(tester, size: size);
      await share(tester, const SharedItem(subject: 'A\nnews story', text: 'https://example.com/story'));
      expect(find.text('New message'), findsOneWidget);

      await sendToPat(tester);
      final sent = api.sent.single;
      expect((sent.subject, sent.bodyText), ('A news story', 'https://example.com/story'));
      expect(sent.uploads, isEmpty);
      expect(find.text('New message'), findsNothing);
      expect(shared.endings, ['Sending…']);
    });
  }

  testWidgets('shared files are attached to an empty email', (tester) async {
    final api = await pumpApp(tester);
    await share(tester, const SharedItem(files: [photo, note]));
    expect(find.text('cat.jpg'), findsOneWidget);

    await sendToPat(tester);
    final sent = api.sent.single;
    expect((sent.subject, sent.bodyText), ('', ''));
    expect(sent.uploads.map((id) => api.uploads[id]), ['cat.jpg', 'note.pdf']);
  });

  testWidgets('a removed file is not sent', (tester) async {
    final api = await pumpApp(tester);
    await share(tester, const SharedItem(files: [photo, note]));
    await tester.tap(find.byTooltip('Remove cat.jpg'));
    await tester.pumpAndSettle();
    await sendToPat(tester);
    expect(api.sent.single.uploads.map((id) => api.uploads[id]), ['note.pdf']);
  });

  testWidgets('recipients the other app gave are filled in', (tester) async {
    final api = await pumpApp(tester);
    await share(tester, const SharedItem(text: 'Hi', to: ['dana@example.com'], cc: ['sam@example.com']));
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent.single.to.single.email, 'dana@example.com');
    expect(api.sent.single.cc.single.email, 'sam@example.com');
  });

  testWidgets('closing keeps the shared email in Drafts with its files', (tester) async {
    final api = await pumpApp(tester);
    await share(tester, const SharedItem(files: [photo]));
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(api.drafts.values.single.outgoing.uploads, hasLength(1));
    expect(shared.endings, ['Saved to Drafts']);
  });

  testWidgets('something shared before sign-in waits for it', (tester) async {
    shared.share(const SharedItem(text: 'Later'));
    await pumpApp(tester, signedIn: false);
    expect(find.text('Later'), findsNothing);
    await tester.pumpWidget(const SizedBox());
    await pumpApp(tester);
    expect(find.text('Later'), findsOneWidget);
  });

  testWidgets('Send waits for a file that is still on its way', (tester) async {
    final api = await pumpApp(tester);
    shared.hold = Completer<void>();
    shared.share(const SharedItem(files: [photo], to: ['dana@example.com']));
    // A spinner turns, so the screen never settles.
    await tester.pump();
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    await tester.tap(find.text('Send'));
    await tester.pump(const Duration(seconds: 1));
    expect(api.sent, isEmpty);

    shared.hold!.complete();
    await tester.pumpAndSettle();
    expect(api.sent.single.uploads, hasLength(1));
  });

  testWidgets('a file that fails stops Send until it is tried again', (tester) async {
    final api = await pumpApp(tester);
    final content = shared.bytes.remove(photo.uri)!;
    await share(tester, const SharedItem(files: [photo]));
    await sendToPat(tester);
    expect(api.sent, isEmpty);
    expect(screenText(tester), contains('cat.jpg is not attached'));

    shared.bytes[photo.uri] = content;
    await tester.tap(find.byTooltip('Try cat.jpg again'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent.single.uploads, hasLength(1));
  });

  testWidgets('files over 25 MB together are refused, and the draft says what is missing', (tester) async {
    final api = await pumpApp(tester);
    shared.bytes[photo.uri] = Uint8List(maxAttachedBytes);
    await share(tester, const SharedItem(files: [photo, note]));
    expect(screenText(tester), contains('Too big'));
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(api.drafts.values.single.outgoing.uploads, hasLength(1));
    expect(shared.endings, ['Saved to Drafts without note.pdf']);
  });

  testWidgets('a login that ran out shows sign-in and stays in the app', (tester) async {
    await pumpApp(tester, api: _SignedOutOnUpload());
    await share(tester, const SharedItem(files: [photo]));
    expect(find.text('New message'), findsNothing);
    expect(shared.endings, isEmpty);
  });
}

class _SignedOutOnUpload extends FakeMailApi {
  @override
  Future<String> upload(String filename, Uint8List bytes) async => throw const SignInAgain();
}
