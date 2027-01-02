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
  move,
  mute,
  unmute,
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

  /// These have no button of their own, because a phone has no room for it.
  static const _inMenu = {BulkAction.move, BulkAction.mute, BulkAction.unmute, BulkAction.reportSpam};

  static (String, IconData) _look(BulkAction action) => switch (action) {
    BulkAction.archive => ('Archive', Icons.archive_outlined),
    BulkAction.moveToInbox || BulkAction.restore => ('Move to Inbox', Icons.move_to_inbox_outlined),
    BulkAction.delete => ('Delete', Icons.delete_outline),
    BulkAction.discardDraft => ('Discard draft', Icons.delete_outline),
    BulkAction.markRead => ('Mark read', Icons.mark_email_read_outlined),
    BulkAction.markUnread => ('Mark unread', Icons.mark_email_unread_outlined),
    BulkAction.snooze => ('Snooze', Icons.schedule),
    BulkAction.labels => ('Labels', Icons.label_outline),
    BulkAction.move => ('Move to', Icons.drive_file_move_outline),
    BulkAction.mute => ('Mute', Icons.notifications_off_outlined),
    BulkAction.unmute => ('Unmute', Icons.notifications_outlined),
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
                child: Row(children: _buttons()),
              ),
            ),
          ],
        ),
      ),
    );
  }

  List<Widget> _buttons() {
    final inMenu = actions.where(_inMenu.contains).toList();
    return [
      for (final action in actions)
        if (!_inMenu.contains(action)) _button(action),
      _selectAll(),
      if (inMenu.isNotEmpty) _menu(inMenu),
    ];
  }

  Widget _menu(List<BulkAction> inMenu) => PopupMenuButton<BulkAction>(
    tooltip: 'More',
    icon: const Icon(Icons.more_vert),
    onSelected: onAction,
    itemBuilder: (_) => [
      for (final action in inMenu) PopupMenuItem(value: action, child: Text(_look(action).$1)),
    ],
  );

  Widget _button(BulkAction action) {
    final (name, icon) = _look(action);
    return IconButton(tooltip: name, icon: Icon(icon), onPressed: () => onAction(action));
  }

  Widget _selectAll() => IconButton(tooltip: 'Select all', icon: const Icon(Icons.select_all), onPressed: onSelectAll);
}
