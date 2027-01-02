// Every example in shared/api/examples/ parses into the app's models.
// The server's test checks the same files against openapi.yaml, so a
// change on either side that breaks the other fails here or there.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';

Map<String, dynamic> example(String name) =>
    jsonDecode(File('../shared/api/examples/$name.json').readAsStringSync())
        as Map<String, dynamic>;

void main() {
  test('ThreadPage', () {
    final page = ThreadPage.fromJson(example('ThreadPage'));
    expect(page.threads, hasLength(3));
    expect(page.threads[1].kevin.verdict, Verdict.phishing);
    expect(page.threads[0].triage!.priority, Priority.needsYou);
    expect(page.threads[2].quickAction!.kind, 'unsubscribe');
  });

  test('Thread', () {
    final t = Thread.fromJson(example('Thread'));
    expect(t.messages.single.from.shown, 'Dana Whitfield');
    expect(t.summary!.asksYou, isNotNull);
    expect(t.canMakeTask, isTrue);
    expect(EmailTask.fromJson(example('EmailTask')).isNew, isTrue);
  });

  test('Event, Settings, Connection, KevinSummary', () {
    expect(MailEvent.fromJson(example('Event')).mark!.verdict, Verdict.phishing);
    expect(Settings.fromJson(example('Settings')).briefingTime, '08:00');
    expect(Connection.fromJson(example('Connection')).postQuantum, isTrue);
    expect(KevinSummary.fromJson(example('KevinSummary')).points, isNotEmpty);
  });

  test('Me, Briefing, SearchPage, Draft, Fix', () {
    final me = Me.fromJson(example('Me'));
    expect(me.accounts.single.kind, ProviderKind.gmail);
    expect(me.accounts.single.status, AccountStatus.connected);
    expect(Briefing.fromJson(example('Briefing')).needsYou, 3);
    final hit = SearchPage.fromJson(example('SearchPage')).hits.single;
    expect(hit.snippet.substring(hit.highlights.single.$1, hit.highlights.single.$2), 'check out');
    final d = Draft.fromJson(example('Draft'));
    expect(Outgoing.fromJson(d.outgoing.toJson()).to.single.email, 'dana@example.com');
    expect(Fix.fromJson(example('Fix')).replacement, 'have');
  });

  test('NudgeList', () {
    final nudge = Nudge.fromJson((example('NudgeList')['nudges'] as List).single as Map<String, dynamic>);
    expect(nudge.to.single.email, 'sam@example.com');
    expect(nudge.sentAt, DateTime.utc(2026, 11, 30, 15));
  });

  test('OutboxList', () {
    final mail = example('OutboxList')['mail'] as List;
    final [scheduled, failed] = [for (final item in mail) OutboxMail.fromJson(item as Map<String, dynamic>)];
    expect((scheduled.isScheduled, scheduled.needsAttention), (true, false));
    expect((failed.state, failed.needsAttention), (OutboxState.failed, true));
  });

  test('an unknown verdict reads as none', () {
    expect(KevinMark.fromJson({'verdict': 'scam_v2'}).verdict, Verdict.none);
  });

  test('a draft with no recipients can still be opened and searched', () async {
    final api = FakeMailApi();
    final d = await api.saveDraft(const Outgoing(accountId: 'a_gmail', to: [], subject: 'Plans', bodyText: 'Ideas'));
    expect((await api.thread('t_${d.id}')).messages.single.from.email, isNotEmpty);
    expect((await api.search('')).hits, isNotEmpty);
  });

  test('DebugReport', () {
    final report = DebugReport.fromJson(example('DebugReport'));
    expect(report.reason, 'crash');
    expect(report.analysis, contains('inbox.dart'));
    expect(report.analysisError, isNull);
  });

  test('KevinMemory', () {
    final memory = KevinMemory.fromJson(example('KevinMemory'));
    expect(memory.isAvailable, isTrue);
    expect(memory.isOn, isFalse);
  });

  test('BookingList', () {
    final found = BookingList.fromJson(example('BookingList'));
    expect(found.calendarAddress!.host, 'calendar.example.com');
    final [flight, stay] = found.bookings;
    expect((flight.start, flight.endTimeZone, flight.byKevin), ('2027-03-04T20:15', 'America/New_York', false));
    expect((stay.allDay, stay.end, stay.timeZone), (true, '2027-03-08', null));
  });

  test('ContactList', () {
    final contacts = example('ContactList')['contacts'] as List;
    final addresses = [for (final contact in contacts) Address.fromJson(contact as Map<String, dynamic>)];
    expect(addresses.map((address) => address.shown), ['Dana Whitfield', 'sam@example.com']);
  });

  test('MessageInvitation', () {
    final json = example('MessageInvitation')['invitation'] as Map<String, dynamic>;
    final invitation = Invitation.fromJson(json);
    expect(invitation.organizer!.shown, 'Dana Whitfield');
    expect(invitation.guests.last.note, "Can't wait");
    expect(invitation.myAnswer, isNull);
  });

  test('BlockedSenderList', () {
    final senders = example('BlockedSenderList')['senders'] as List;
    final blocked = BlockedSender.fromJson(senders.single as Map<String, dynamic>);
    expect(blocked.email, 'pest@example.com');
    expect(blocked.blockedAt.toUtc(), DateTime.utc(2026, 12, 5, 17));
  });

  test('SubscriptionList', () {
    final list = SubscriptionList.fromJson(example('SubscriptionList'));
    expect(list.days, 90);
    expect(list.subscriptions.first.sender.shown, 'The Weekly Loaf');
    expect(list.subscriptions.first.recentCount, 12);
    expect(list.subscriptions.first.unsubscribedAt, isNull);
    expect(list.subscriptions.last.isBlocked, isTrue);
    expect(list.subscriptions.last.unsubscribedAt!.toUtc(), DateTime.utc(2026, 11, 20, 18));
  });

  test('Unsubscribed', () {
    expect(example('Unsubscribed')['website'], 'https://weeklyloaf.example/u/123');
  });

  test('every example has a test above', () {
    final names = Directory('../shared/api/examples')
        .listSync()
        .map((f) => f.uri.pathSegments.last)
        .where((n) => n.endsWith('.json'))
        .toSet();
    expect(names, {
      'ThreadPage.json', 'Thread.json', 'Event.json', 'Settings.json',
      'Connection.json', 'KevinSummary.json', 'Me.json', 'Briefing.json',
      'SearchPage.json', 'Draft.json', 'Fix.json', 'DebugReport.json',
      'KevinMemory.json', 'MessageInvitation.json', 'ContactList.json', 'NudgeList.json',
      'EmailTask.json', 'BookingList.json', 'OutboxList.json',
      'BlockedSenderList.json', 'SubscriptionList.json', 'Unsubscribed.json',
    });
  });
}
