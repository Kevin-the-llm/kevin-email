// The flights, stays, tables and tickets in a thread, each with "Add to
// calendar". The button opens Kevin Calendar with the event filled in, and
// the person saves it there.
import 'package:flutter/material.dart';

import '../data/models.dart';
import '../platform/app_log.dart';
import '../platform/calendar_opener.dart';
import 'look.dart';
import 'report.dart';
import 'widgets.dart';

/// The details of a new event, as Kevin Calendar reads them from a link.
/// [subject] says there which email the event came from.
String calendarDetails(Booking booking, String subject) {
  final details = {
    'title': booking.title,
    'start': booking.start,
    'end': ?booking.end,
    if (booking.allDay) 'all_day': 'true',
    'zone': ?booking.timeZone,
    'end_zone': ?booking.endTimeZone,
    if (booking.location.isNotEmpty) 'place': booking.location,
    if (booking.notes.isNotEmpty) 'notes': booking.notes,
    if (subject.isNotEmpty) 'email': subject,
    if (booking.byKevin) 'by': 'kevin',
  };
  return Uri(queryParameters: details).query;
}

/// When a booking starts, and for whole days also the last one.
String bookingWhen(BuildContext context, Booking booking) {
  final words = MaterialLocalizations.of(context);
  final start = DateTime.parse(booking.start);
  if (!booking.allDay) {
    return '${words.formatFullDate(start)} at ${TimeOfDay.fromDateTime(start).format(context)}';
  }
  if (booking.end == null) return words.formatFullDate(start);
  final dayAfter = DateTime.parse(booking.end!);
  final lastDay = DateTime(dayAfter.year, dayAfter.month, dayAfter.day - 1);
  if (!lastDay.isAfter(start)) return words.formatFullDate(start);
  return '${words.formatMediumDate(start)} to ${words.formatMediumDate(lastDay)}';
}

class BookingsCard extends StatelessWidget {
  const BookingsCard({super.key, required this.found, required this.subject, required this.margin});
  final BookingList found;
  final String subject;
  final EdgeInsets margin;

  Future<void> _add(BuildContext context, Booking booking) async {
    final opened = await openCalendar(found.calendarAddress!, calendarDetails(booking, subject));
    if (opened) return;
    logEvent('calendar.not_opened');
    if (context.mounted) say(context, 'Kevin Calendar could not be opened.');
  }

  @override
  Widget build(BuildContext context) {
    final readByKevin = [
      for (final booking in found.bookings)
        if (booking.byKevin) booking,
    ];
    return MailCard(
      margin: margin,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final (index, booking) in found.bookings.indexed) ...[
            if (index > 0) const SizedBox(height: 16),
            _booking(context, booking),
          ],
          if (readByKevin.isNotEmpty) _kevinNote(context, readByKevin),
        ],
      ),
    );
  }

  Widget _booking(BuildContext context, Booking booking) {
    final p = context.mail;
    final small = TextStyle(fontSize: 13.5, height: 1.4, color: p.soft);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          booking.title,
          style: TextStyle(fontSize: 15, fontWeight: FontWeight.w800, color: p.ink),
        ),
        Text(bookingWhen(context, booking), style: small),
        if (booking.location.isNotEmpty) Text(booking.location, style: small),
        const SizedBox(height: 8),
        SoftButton(
          label: 'Add to calendar',
          icon: Icons.event_outlined,
          onPressed: () => _add(context, booking),
        ),
      ],
    );
  }

  Widget _kevinNote(BuildContext context, List<Booking> readByKevin) {
    final lines = [for (final booking in readByKevin) '${booking.title}, ${bookingWhen(context, booking)}'];
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Row(
        children: [
          Expanded(
            child: Text(
              'Kevin read this in the email. Check it before you save.',
              style: TextStyle(fontSize: 12, color: context.mail.soft),
            ),
          ),
          ReportKevinButton(feature: 'Add to calendar', kevinWords: lines.join('\n')),
        ],
      ),
    );
  }
}
