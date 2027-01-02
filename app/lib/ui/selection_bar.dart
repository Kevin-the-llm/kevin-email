// The bar above a list while several threads are selected.
import 'package:flutter/material.dart';

import 'look.dart';

/// What can be done to all selected threads at once.
enum BulkAction {
  archive,
  moveToInbox,
  restore,
  delete,
  discardDraft,
  markRead,
  markUnread,
  snooze,
  labels,
  reportSpam,
}

class SelectionBar extends StatelessWidget {
  const SelectionBar({
    super.key,
    required this.count,
    required this.actions,
    required this.onAction,
    required this.onSelectAll,
    required this.onClose,
  });

  final int count;

  /// What fits this list, in the order of the buttons.
  final List<BulkAction> actions;
  final ValueChanged<BulkAction> onAction;
  final VoidCallback onSelectAll, onClose;

  static (String, IconData) _look(BulkAction action) => switch (action) {
    BulkAction.archive => ('Archive', Icons.archive_outlined),
    BulkAction.moveToInbox || BulkAction.restore => ('Move to Inbox', Icons.move_to_inbox_outlined),
    BulkAction.delete => ('Delete', Icons.delete_outline),
    BulkAction.discardDraft => ('Discard draft', Icons.delete_outline),
    BulkAction.markRead => ('Mark read', Icons.mark_email_read_outlined),
    BulkAction.markUnread => ('Mark unread', Icons.mark_email_unread_outlined),
    BulkAction.snooze => ('Snooze', Icons.schedule),
    BulkAction.labels => ('Labels', Icons.label_outline),
    BulkAction.reportSpam => ('Report spam', Icons.report_outlined),
  };

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Material(
      color: p.tint,
      child: SizedBox(
        height: 52,
        child: Row(
          children: [
            IconButton(tooltip: 'Clear selection', icon: const Icon(Icons.close), onPressed: onClose),
            Semantics(
              liveRegion: true,
              label: '$count selected',
              excludeSemantics: true,
              child: Text(
                '$count',
                style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800, color: p.ink),
              ),
            ),
            // Smaller on a very narrow phone, where they don't all fit.
            Expanded(
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.centerRight,
                child: Row(children: [for (final action in actions) _button(action), _selectAll()]),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _button(BulkAction action) {
    final (name, icon) = _look(action);
    return IconButton(tooltip: name, icon: Icon(icon), onPressed: () => onAction(action));
  }

  Widget _selectAll() => IconButton(tooltip: 'Select all', icon: const Icon(Icons.select_all), onPressed: onSelectAll);
}
