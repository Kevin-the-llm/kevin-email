// Asks for a time to come: a few that fit most days, or any date and time.
import 'package:flutter/material.dart';

import 'look.dart';
import 'widgets.dart';

/// A time to choose, such as "Tomorrow morning".
typedef LaterChoice = ({String name, DateTime time});

const _morningHour = 8;
const _afternoonHour = 13;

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
