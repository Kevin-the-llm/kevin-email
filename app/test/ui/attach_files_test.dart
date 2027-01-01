// The paperclip: picking files for an email.
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/platform/file_picker.dart';
import 'package:kevinmail/platform/file_picker_android.dart' as android;

import 'helpers.dart';

PickedFile _file(String name) => PickedFile(name: name, size: 10, read: (_) async => Uint8List(10));

void main() {
  final realPicker = pickFiles;
  tearDown(() => pickFiles = realPicker);

  testWidgets('picked files go out with a new email', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.text('Compose'));
    await tester.pumpAndSettle();
    pickFiles = () async => [_file('cat.jpg'), _file('note.pdf')];
    await tester.tap(find.byTooltip('Attach a file'));
    await tester.pumpAndSettle();
    pickFiles = () async => [_file('later.txt')];
    await tester.tap(find.byTooltip('Attach a file'));
    await tester.pumpAndSettle();

    await tester.enterText(find.widgetWithText(TextField, 'Add someone'), 'pat@example.com');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent.single.uploads.map((id) => api.uploads[id]), ['cat.jpg', 'note.pdf', 'later.txt']);
  });

  testWidgets('going back from the picker leaves no draft', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.text('Compose'));
    await tester.pumpAndSettle();
    pickFiles = () async => const [];
    await tester.tap(find.byTooltip('Attach a file'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Close draft'));
    await tester.pumpAndSettle();
    expect(api.drafts, isEmpty);
  });

  testWidgets("the web's reply box attaches files, and is empty again after Send", (tester) async {
    final api = await pumpApp(tester, size: desktop);
    await tester.tap(find.text((await api.threads(MailView.inbox)).threads.first.subject).first);
    await tester.pumpAndSettle();
    pickFiles = () async => [_file('cat.jpg')];
    final attach = find.text('Attach a file');
    await tester.ensureVisible(attach);
    await tester.tap(attach);
    await tester.pumpAndSettle();
    expect(find.text('cat.jpg'), findsOneWidget);

    await tester.ensureVisible(find.text('Send'));
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(api.sent.single.uploads, hasLength(1));
    expect(find.text('cat.jpg'), findsNothing);
  });

  testWidgets("Android's answer becomes files to read", (tester) async {
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(platformChannel, (call) async {
      if (call.method == 'readShared') return Uint8List(3);
      return [
        {'uri': 'content://files/1', 'name': 'cat.jpg', 'size': null},
      ];
    });
    addTearDown(() => messenger.setMockMethodCallHandler(platformChannel, null));
    final picked = (await android.pickFiles()).single;
    expect((picked.name, picked.size), ('cat.jpg', null));
    expect(await picked.read(100), hasLength(3));
  });
}
