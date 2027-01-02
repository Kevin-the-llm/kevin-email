// Gmail's keyboard shortcuts, for the wide layout. The layout says which keys
// do something right now, and this finds out which one was pressed.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'current_settings.dart';
import 'look.dart';
import 'widgets.dart';

/// What to do by key: "c", "#", "Enter", or two keys one after the other, "g i".
typedef KeyActions = Map<String, VoidCallback>;

/// Starts a pair, such as "g i".
const _firstKeys = {'g', '*'};
const _longestPause = Duration(seconds: 2);

class MailShortcuts extends StatefulWidget {
  const MailShortcuts({super.key, required this.actions, required this.child});

  /// Asked at every key, because it depends on what is open.
  final KeyActions Function() actions;
  final Widget child;

  @override
  State<MailShortcuts> createState() => _MailShortcutsState();
}

class _MailShortcutsState extends State<MailShortcuts> {
  ModalRoute<Object?>? _route;
  bool _isOn = false;

  /// The first key of a pair, and when it was pressed.
  String? _firstKey;
  Duration _firstKeyAt = Duration.zero;

  @override
  void initState() {
    super.initState();
    // Not a Focus: after a click on a row or on nothing, no widget has it.
    HardwareKeyboard.instance.addHandler(_onKey);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _route = ModalRoute.of(context);
    _isOn = CurrentSettings.of(context)?.keyboardShortcuts ?? false;
  }

  @override
  void dispose() {
    HardwareKeyboard.instance.removeHandler(_onKey);
    super.dispose();
  }

  /// True when the key did something, so that the browser leaves it alone.
  bool _onKey(KeyEvent event) {
    if (event is! KeyDownEvent || !_isListening) return false;
    final key = _nameOf(event);
    if (key == null) return false;
    final keys = _withFirstKey(key, event.timeStamp);
    _firstKey = null;
    final action = widget.actions()[keys];
    if (action != null) {
      action();
      return true;
    }
    if (!_firstKeys.contains(key)) return false;
    _firstKey = key;
    _firstKeyAt = event.timeStamp;
    return true;
  }

  /// Not while the person types, or while a dialog or a menu is open.
  bool get _isListening {
    if (!_isOn || !(_route?.isCurrent ?? true)) return false;
    final focused = FocusManager.instance.primaryFocus?.context;
    return focused?.findAncestorWidgetOfExactType<EditableText>() == null;
  }

  /// The key as people read it, such as "#". Null for keys like Shift, and for
  /// the browser's own shortcuts.
  String? _nameOf(KeyEvent event) {
    final keyboard = HardwareKeyboard.instance;
    if (keyboard.isControlPressed || keyboard.isMetaPressed) return null;
    if (event.logicalKey != LogicalKeyboardKey.enter) return event.character;
    // Enter presses the button that has the focus.
    final isOnButton = FocusManager.instance.primaryFocus is! FocusScopeNode;
    return isOnButton ? null : 'Enter';
  }

  String _withFirstKey(String key, Duration now) {
    final isPair = _firstKey != null && now - _firstKeyAt <= _longestPause;
    return isPair ? '$_firstKey $key' : key;
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

const _help = {
  'Move around': {
    'j': 'Next email',
    'k': 'Previous email',
    'o or Enter': 'Open',
    'u': 'Back to the list',
    '/': 'Search',
    'g then i': 'Inbox',
    'g then s': 'Starred',
    'g then b': 'Snoozed',
    'g then t': 'Sent',
    'g then d': 'Drafts',
    'g then a': 'All mail',
  },
  'Write': {
    'c': 'Compose',
    'r': 'Reply',
    'a': 'Reply all',
    'f': 'Forward',
    'Ctrl or Cmd + Enter': 'Send',
  },
  'Do something with an email': {
    'e': 'Archive',
    '#': 'Delete',
    'm': 'Mute',
    'b': 'Snooze',
    's': 'Star or unstar',
    '!': 'Report spam',
    'l': 'Labels',
    'v': 'Move to',
    'Shift + i': 'Mark as read',
    'Shift + u': 'Mark as unread',
    'Shift + t': 'Add to Kevin Tasks',
    'z': 'Undo',
  },
  'Select': {
    'x': 'Select',
    '* then a': 'All',
    '* then n': 'None',
    '* then r': 'Read',
    '* then u': 'Unread',
    '* then s': 'Starred',
    '* then t': 'Not starred',
  },
};

/// The list of all shortcuts.
Future<void> showShortcutHelp(BuildContext context) => showDialog<void>(
  context: context,
  builder: (dialog) => AlertDialog(
    title: const Text('Keyboard shortcuts'),
    content: SizedBox(
      width: 420,
      child: ListView(
        shrinkWrap: true,
        children: [
          for (final group in _help.entries) ...[
            SectionTitle(group.key),
            for (final shortcut in group.value.entries) _HelpRow(keys: shortcut.key, name: shortcut.value),
          ],
        ],
      ),
    ),
    actions: [TextButton(onPressed: () => Navigator.pop(dialog), child: const Text('Close'))],
  ),
);

class _HelpRow extends StatelessWidget {
  const _HelpRow({required this.keys, required this.name});
  final String keys, name;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
    child: Row(
      children: [
        SizedBox(
          width: 150,
          child: Text(
            keys,
            style: TextStyle(fontWeight: FontWeight.w800, color: context.mail.ink),
          ),
        ),
        Expanded(child: Text(name)),
      ],
    ),
  );
}
