// What a swipe over an email in a list does: the choices in Settings, and how
// each one looks under the row.
import 'package:flutter/material.dart';

import '../data/models.dart';

String swipeName(Swipe swipe) => switch (swipe) {
  Swipe.archive => 'Archive',
  Swipe.delete => 'Delete',
  Swipe.readUnread => 'Mark as read/unread',
  Swipe.move => 'Move to',
  Swipe.snooze => 'Snooze',
  Swipe.none => 'None',
};

/// A swipe over one row, in one direction.
class RowSwipe {
  const RowSwipe({required this.name, required this.icon, required this.run, this.leavesAtOnce = false});

  final String name;
  final IconData icon;
  final Future<void> Function() run;

  /// The row slides away before [run]. Otherwise it slides back, because the
  /// email stays in the list or [run] still asks something.
  final bool leavesAtOnce;
}
