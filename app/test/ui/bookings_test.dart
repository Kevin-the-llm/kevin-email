// "Add to calendar" on mail with a flight, stay, table or ticket.
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/platform/link_opener.dart';
import 'package:kevinmail/ui/bookings_card.dart';

import 'helpers.dart';

const _subject = 'Please confirm your cleaning on Thursday';

const _flight = Booking(
  title: 'Flight to New York (UA 110)',
  allDay: false,
  start: '2027-03-04T20:15',
  end: '2027-03-04T23:30',
  timeZone: 'America/Chicago',
  endTimeZone: 'America/New_York',
  location: "Chicago O'Hare (ORD)",
  notes: 'Seat: 9A\nBooking number: A&B+1',
);

const _stay = Booking(title: 'Stay at Harbor Inn', allDay: true, start: '2027-03-04', end: '2027-03-08', byKevin: true);

FakeMailApi _apiWith(List<Booking> bookings) {
  final api = FakeMailApi();
  final calendar = Uri.parse('https://calendar.example.com');
  api.foundBookings['t_dental'] = BookingList(calendarAddress: calendar, bookings: bookings);
  return api;
}

/// Opens the thread and gives back the web addresses that are opened later.
Future<List<Uri>> _openThread(WidgetTester tester, FakeMailApi api) async {
  final opened = <Uri>[];
  final realOpener = openInBrowser;
  openInBrowser = (address) async {
    opened.add(address);
    return true;
  };
  addTearDown(() => openInBrowser = realOpener);
  await pumpApp(tester, api: api);
  await tester.tap(find.text(_subject).first);
  await tester.pumpAndSettle();
  return opened;
}

Future<void> _tapAdd(WidgetTester tester) async {
  await tester.ensureVisible(find.text('Add to calendar').first);
  await tester.tap(find.text('Add to calendar').first);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('a flight opens the calendar website filled in', (tester) async {
    final opened = await _openThread(tester, _apiWith([_flight]));
    expect(find.text('Flight to New York (UA 110)'), findsOneWidget);
    expect(find.text('Thursday, March 4, 2027 at 8:15 PM'), findsOneWidget);
    expect(find.textContaining('Kevin read this'), findsNothing);
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    await _tapAdd(tester);
    debugDefaultTargetPlatformOverride = null;
    final address = opened.single;
    expect(address.toString(), startsWith('https://calendar.example.com/#add?'));
    expect(Uri.splitQueryString(address.fragment.substring('add?'.length)), {
      'title': _flight.title,
      'start': '2027-03-04T20:15',
      'end': '2027-03-04T23:30',
      'zone': 'America/Chicago',
      'end_zone': 'America/New_York',
      'place': _flight.location,
      'notes': _flight.notes,
      'email': _subject,
    });
  });

  testWidgets('a stay shows its last day, and says that Kevin read it', (tester) async {
    await _openThread(tester, _apiWith([_stay]));
    expect(find.text('Thu, Mar 4 to Sun, Mar 7'), findsOneWidget);
    expect(find.textContaining('Kevin read this'), findsOneWidget);
    expect(Uri.splitQueryString(calendarDetails(_stay, '')), {
      'title': _stay.title,
      'start': '2027-03-04',
      'end': '2027-03-08',
      'all_day': 'true',
      'by': 'kevin',
    });
  });

  for (final isInstalled in [true, false]) {
    testWidgets('on a phone ${isInstalled ? 'with' : 'without'} the calendar app', (tester) async {
      final asked = <String>[];
      final messenger = tester.binding.defaultBinaryMessenger;
      final opened = await _openThread(tester, _apiWith([_flight]));
      messenger.setMockMethodCallHandler(platformChannel, (call) async {
        if (call.method != 'addToCalendar') return null;
        asked.add((call.arguments as Map)['details'] as String);
        return isInstalled;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(platformChannel, null));
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      await _tapAdd(tester);
      debugDefaultTargetPlatformOverride = null;
      expect(asked, [calendarDetails(_flight, _subject)]);
      expect(opened, hasLength(isInstalled ? 0 : 1));
    });
  }

  testWidgets('no bookings, no card', (tester) async {
    await _openThread(tester, FakeMailApi());
    expect(find.text('Add to calendar'), findsNothing);
  });
}
