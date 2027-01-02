// Asks for a time to come: a few that fit most days, or any date and time.
import 'package:flutter/material.dart';

import 'look.dart';
import 'widgets.dart';

/// A time to choose, such as "Tomorrow morning".
typedef LaterChoice = ({String name, DateTime time});

const _morningHour = 8;
const _afternoonHour = 13;
const _eveningHour = 18;

DateTime _onDay(DateTime now, int daysAhead, int hour) => DateTime(now.year, now.month, now.day + daysAhead, hour);

/// Days until the next [weekday], at least one.
int _daysUntil(DateTime now, int weekday) {
  final days = (weekday - now.weekday) % DateTime.daysPerWeek;
  return days == 0 ? DateTime.daysPerWeek : days;
}

/// The times that Gmail offers for sending later.
List<LaterChoice> sendChoices(DateTime now) {
  final daysToMonday = _daysUntil(now, DateTime.monday);
  return [
    (name: 'Tomorrow morning', time: _onDay(now, 1, _morningHour)),
    (name: 'Tomorrow afternoon', time: _onDay(now, 1, _afternoonHour)),
    if (daysToMonday > 1) (name: 'Monday morning', time: _onDay(now, daysToMonday, _morningHour)),
  ];
}

/// The times that Gmail offers for snoozing.
List<LaterChoice> snoozeChoices(DateTime now) {
  final daysToMonday = _daysUntil(now, DateTime.monday);
  return [
    // Not for a moment that is nearly there.
    if (now.hour < _eveningHour - 1) (name: 'Later today', time: _onDay(now, 0, _eveningHour)),
    (name: 'Tomorrow', time: _onDay(now, 1, _morningHour)),
    if (now.weekday < DateTime.friday)
      (name: 'This weekend', time: _onDay(now, _daysUntil(now, DateTime.saturday), _morningHour)),
    if (daysToMonday > 1) (name: 'Next week', time: _onDay(now, daysToMonday, _morningHour)),
  ];
}

/// Asks until when mail has to stay away. Null when the person chooses none.
Future<DateTime?> askSnooze(BuildContext context) =>
    askWhen(context, title: 'Snooze until', choices: snoozeChoices(mailNow().toLocal()));

const _weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/// "today at 6:00 PM", "tomorrow at 8:00 AM", "Mon, Jan 4 at 8:00 AM".
String laterTime(DateTime when) {
  final time = when.toLocal();
  final now = mailNow().toLocal();
  final clock = clockTime(time);
  if (DateUtils.isSameDay(time, now)) return 'today at $clock';
  if (DateUtils.isSameDay(time, _onDay(now, 1, 0))) return 'tomorrow at $clock';
  final date = time.year == now.year ? monthAndDay(time) : '${monthAndDay(time)}, ${time.year}';
  return '${_weekdays[time.weekday - 1]}, $date at $clock';
}

/// Lets the person choose one of [choices] or a time of their own. Null when
/// they choose none.
Future<DateTime?> askWhen(BuildContext context, {required String title, required List<LaterChoice> choices}) async {
  final chosen = await showDialog<Object>(
    context: context,
    builder: (dialog) => SimpleDialog(
      title: Text(title),
      children: [
        for (final choice in choices)
          SimpleDialogOption(
            onPressed: () => Navigator.pop(dialog, choice.time),
            child: _ChoiceRow(name: choice.name, time: laterTime(choice.time)),
          ),
        SimpleDialogOption(
          onPressed: () => Navigator.pop(dialog, _ownTime),
          child: const _ChoiceRow(name: 'Pick date and time'),
        ),
      ],
    ),
  );
  if (chosen is DateTime) return chosen;
  if (chosen != _ownTime || !context.mounted) return null;
  return _askOwnTime(context);
}

const _ownTime = 'own';

Future<DateTime?> _askOwnTime(BuildContext context) async {
  final now = mailNow().toLocal();
  final day = await showDatePicker(
    context: context,
    firstDate: now,
    lastDate: now.add(const Duration(days: 365)),
    initialDate: _onDay(now, 1, 0),
  );
  if (day == null || !context.mounted) return null;
  final clock = await showTimePicker(
    context: context,
    initialTime: const TimeOfDay(hour: _morningHour, minute: 0),
  );
  if (clock == null || !context.mounted) return null;
  final time = DateTime(day.year, day.month, day.day, clock.hour, clock.minute);
  if (time.isAfter(now)) return time;
  say(context, 'That time has already passed.');
  return null;
}

class _ChoiceRow extends StatelessWidget {
  const _ChoiceRow({required this.name, this.time});
  final String name;
  final String? time;

  @override
  Widget build(BuildContext context) => ConstrainedBox(
    constraints: const BoxConstraints(minHeight: 36),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        Text(name, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
        if (time != null) Text(time!, style: TextStyle(fontSize: 13, color: context.mail.soft)),
      ],
    ),
  );
}

/// "Snoozed until tomorrow at 8:00 AM", in a row or above an open email.
class SnoozedNote extends StatelessWidget {
  const SnoozedNote(this.until, {super.key});
  final DateTime until;

  @override
  Widget build(BuildContext context) {
    final color = context.mail.chipInk;
    return Row(
      children: [
        Icon(Icons.schedule, size: 15, color: color),
        const SizedBox(width: 4),
        Flexible(
          child: Text(
            'Snoozed until ${laterTime(until)}',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: color),
          ),
        ),
      ],
    );
  }
}
