// Opening Kevin Calendar with a new event filled in: the app on the phone
// (Bridge.kt), or else its website. The calendar reads the same details from
// both (lib/data/event_link.dart there), and saves nothing by itself.
import 'package:flutter/services.dart';

import 'channel.dart';
import 'link_opener.dart';

/// Opens the calendar with [details], which are written like a web form.
/// False when nothing could open it.
Future<bool> openCalendar(Uri calendarAddress, String details) async {
  if (onAndroid && await _openCalendarApp(details)) return true;
  return openInBrowser(Uri.parse('$calendarAddress/#add?$details'));
}

Future<bool> _openCalendarApp(String details) async {
  try {
    final opened = await platformChannel.invokeMethod<bool>('addToCalendar', {'details': details});
    return opened ?? false;
  } on PlatformException {
    return false;
  }
}
