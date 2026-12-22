import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/home_http.dart';
import 'package:kevinmail/platform/mail_files.dart';

import 'helpers.dart';

const billName = 'bill-december.pdf';

class FakeMailFiles implements MailFiles {
  FileOutcome outcome = FileOutcome.done;
  final asked = <String>[];
  Uint8List? lastBytes;

  @override
  bool canOpen = true;

  @override
  Future<FileOutcome> open(String name, String contentType, Uint8List bytes) => _note('open', name, contentType, bytes);

  @override
  Future<FileOutcome> save(String name, String contentType, Uint8List bytes) => _note('save', name, contentType, bytes);

  Future<FileOutcome> _note(String what, String name, String contentType, Uint8List bytes) async {
    asked.add('$what $name $contentType');
    lastBytes = bytes;
    return outcome;
  }
}

/// A home whose files come when the test says so, or not at all.
class SlowFilesApi extends FakeMailApi {
  final file = Completer<Uint8List>();
  var timesAsked = 0;

  @override
  Future<Uint8List> attachment(String messageId, String attachmentId) {
    timesAsked++;
    return file.future;
  }
}

void main() {
  late FakeMailFiles files;

  setUp(() {
    final realFiles = mailFiles;
    files = FakeMailFiles();
    mailFiles = files;
    addTearDown(() => mailFiles = realFiles);
  });

  Future<void> openBill(WidgetTester tester, {FakeMailApi? api}) async {
    await pumpApp(tester, api: api);
    await tester.scrollUntilVisible(find.textContaining('City Water'), 200, scrollable: listScroller());
    await tester.tap(find.textContaining('City Water').first);
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text(billName), 200, scrollable: listScroller());
    await tester.pumpAndSettle();
  }

  testWidgets('a tap on a file opens it', (tester) async {
    await openBill(tester);
    await tester.tap(find.text(billName));
    await tester.pumpAndSettle();
    expect(files.asked, ['open $billName application/pdf']);
    expect(utf8.decode(files.lastBytes!), startsWith('The file att1'));
  });

  testWidgets('the save button saves it and says so', (tester) async {
    await openBill(tester);
    await tester.tap(find.byTooltip('Save $billName'));
    await tester.pumpAndSettle();
    expect(files.asked, ['save $billName application/pdf']);
    expect(find.text('Saved'), findsOneWidget);
  });

  testWidgets('going back instead of saving says nothing', (tester) async {
    files.outcome = FileOutcome.cancelled;
    await openBill(tester);
    await tester.tap(find.byTooltip('Save $billName'));
    await tester.pumpAndSettle();
    expect(find.byType(SnackBar), findsNothing);
  });

  testWidgets('no app for the file: the person hears they can save it', (tester) async {
    files.outcome = FileOutcome.noApp;
    await openBill(tester);
    await tester.tap(find.text(billName));
    await tester.pumpAndSettle();
    expect(find.text('No app on this phone can open this file. You can save it.'), findsOneWidget);
  });

  testWidgets('in a browser a tap saves', (tester) async {
    files.canOpen = false;
    await openBill(tester);
    await tester.tap(find.text(billName));
    await tester.pumpAndSettle();
    expect(files.asked, ['save $billName application/pdf']);
    expect(find.text('Saved'), findsOneWidget);
  });

  testWidgets('while a file is on its way a second tap does nothing', (tester) async {
    final api = SlowFilesApi();
    await openBill(tester, api: api);
    await tester.tap(find.text(billName));
    await tester.pump();
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    await tester.tap(find.text(billName));
    await tester.pump();
    api.file.complete(Uint8List(3));
    await tester.pumpAndSettle();
    expect(api.timesAsked, 1);
    expect(files.asked, hasLength(1));
  });

  testWidgets('away from home: says so, and the file can be tried again', (tester) async {
    final api = SlowFilesApi();
    await openBill(tester, api: api);
    await tester.tap(find.text(billName));
    await tester.pump();
    api.file.completeError(const NotHome());
    await tester.pumpAndSettle();
    expect(find.text("Can't reach home right now. Try again in a moment."), findsOneWidget);
    expect(files.asked, isEmpty);
    expect(find.byTooltip('Save $billName'), findsOneWidget);
  });

  testWidgets('someone who left the mail gets no file opened later', (tester) async {
    final api = SlowFilesApi();
    await openBill(tester, api: api);
    await tester.tap(find.text(billName));
    await tester.pump();
    await tester.pageBack();
    // One frame starts the way back, one ends it, one takes the mail away.
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(find.text(billName), findsNothing);
    api.file.complete(Uint8List(3));
    await tester.pumpAndSettle();
    expect(files.asked, isEmpty);
  });
}
