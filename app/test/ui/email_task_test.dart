// A task from an email, and the way back from the task to the email.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/platform/emails_to_open.dart';

import 'helpers.dart';

const _cabinSubject = "Re: Cabin weekend, who's bringing what";

/// Plays Android's side: one email that waits, and ones that come later.
class _FakeEmailsToOpen implements EmailsToOpen {
  _FakeEmailsToOpen({this.waiting});

  String? waiting;
  final arrivals = StreamController<String>.broadcast(sync: true);

  @override
  Stream<String> get arrived => arrivals.stream;

  @override
  Future<String?> take() async {
    final id = waiting;
    waiting = null;
    return id;
  }
}

void _playAndroid(_FakeEmailsToOpen emails) {
  final before = emailsToOpen;
  emailsToOpen = emails;
  addTearDown(() => emailsToOpen = before);
}

void main() {
  final button = find.byTooltip('Add to Kevin Tasks');

  testWidgets('one tap makes a task, and Undo takes it back', (tester) async {
    final api = await pumpApp(tester);
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    await tester.tap(button);
    await tester.pumpAndSettle();
    expect(find.text('Added to Kevin Tasks'), findsOneWidget);
    expect(api.tasks.keys, ['t_cabin']);
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(api.tasks, isEmpty);
  });

  testWidgets('a second tap names the task that is there, and can add another', (tester) async {
    final api = await pumpApp(tester);
    final first = await api.makeTask('t_cabin');
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    await tester.tap(button);
    await tester.pumpAndSettle();
    expect(find.text('Already in Kevin Tasks: $_cabinSubject'), findsOneWidget);
    await tester.tap(find.text('Add another'));
    await tester.pumpAndSettle();
    expect(find.text('Added to Kevin Tasks'), findsOneWidget);
    expect(api.tasks['t_cabin']!.id, isNot(first.id));
  });

  testWidgets('the buttons fit on a very narrow phone', (tester) async {
    await pumpApp(tester, size: const Size(320, 640));
    await tester.tap(find.textContaining('Dana Whitfield'));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(tester.getRect(button).left, greaterThan(48));
  });

  testWidgets('a link opens its email once the person is signed in', (tester) async {
    final emails = _FakeEmailsToOpen(waiting: 'm_t_cabin_6');
    _playAndroid(emails);
    await pumpApp(tester);
    expect(find.text(_cabinSubject), findsOneWidget);
    expect(button, findsOneWidget);
    expect(emails.waiting, isNull);
  });

  testWidgets('a link waits while nobody is signed in', (tester) async {
    final emails = _FakeEmailsToOpen(waiting: 'm_t_cabin_6');
    _playAndroid(emails);
    await pumpApp(tester, signedIn: false);
    expect(emails.waiting, 'm_t_cabin_6');
  });

  testWidgets('a tap on a notification opens its thread', (tester) async {
    final emails = _FakeEmailsToOpen();
    _playAndroid(emails);
    await pumpApp(tester);
    emails.arrivals.add('t_cabin');
    await tester.pumpAndSettle();
    expect(button, findsOneWidget);
  });

  testWidgets('a computer shows the email next to the list', (tester) async {
    _playAndroid(_FakeEmailsToOpen(waiting: 'm_t_cabin_6'));
    await pumpApp(tester, size: desktop);
    expect(button, findsOneWidget);
    expect(find.text('Compose'), findsOneWidget);
    expect(find.byType(BackButton), findsNothing);
  });

  testWidgets('a link to an email that is gone says so', (tester) async {
    _playAndroid(_FakeEmailsToOpen(waiting: 'm_gone'));
    await pumpApp(tester);
    expect(find.text("That email isn't here any more."), findsOneWidget);
  });

  test('only the address of an email names one', () {
    expect(messageIdIn(Uri.parse('https://mail.example.com/#/email/m_12ab')), 'm_12ab');
    expect(messageIdIn(Uri.parse('https://mail.example.com/')), isNull);
    expect(messageIdIn(Uri.parse('https://mail.example.com/#/email/m_1/../x')), isNull);
  });
}
