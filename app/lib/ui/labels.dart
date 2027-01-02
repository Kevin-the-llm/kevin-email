// The person's own Gmail labels: the box that changes them, and the chips
// that show them.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import 'look.dart';

/// Reads the labels. Empty when home can't be reached: mail shows without them.
Future<Map<String, List<String>>> readLabels(MailApi api) async {
  try {
    return await api.labels();
  } catch (_) {
    return const {};
  }
}

/// The labels among [all] that a thread has. Its other words, like "inbox",
/// say where it is.
List<String> ownLabels(List<String> threadLabels, List<String> all) => [
  for (final name in all)
    if (threadLabels.contains(name)) name,
];

/// Small chips with the names of labels.
class LabelChips extends StatelessWidget {
  const LabelChips(this.names, {super.key});
  final List<String> names;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Wrap(
      spacing: 6,
      runSpacing: 4,
      children: [
        for (final name in names)
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 1),
            decoration: BoxDecoration(
              border: Border.all(color: p.edge),
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(
              name,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: p.soft),
            ),
          ),
      ],
    );
  }
}

/// "Muted", in a row or above an open email.
class MutedNote extends StatelessWidget {
  const MutedNote({super.key});

  @override
  Widget build(BuildContext context) {
    final color = context.mail.soft;
    return Row(
      children: [
        Icon(Icons.notifications_off_outlined, size: 15, color: color),
        const SizedBox(width: 4),
        Text('Muted', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: color)),
      ],
    );
  }
}

/// Asks which labels some threads get and lose. Gives true for a label to add and
/// false for one to take off, by name. Null when the person changed nothing.
Future<Map<String, bool>?> askLabels(
  BuildContext context, {
  required List<String> names,
  required List<List<String>> labelsOfThreads,
}) => showDialog<Map<String, bool>>(
  context: context,
  builder: (_) => _LabelsDialog(names: names, labelsOfThreads: labelsOfThreads),
);

/// Asks for the one label that some threads move to. Null when the person chooses none.
Future<String?> askMove(BuildContext context, List<String> names) => showDialog<String>(
  context: context,
  builder: (dialog) => SimpleDialog(
    title: const Text('Move to'),
    children: [
      for (final name in names)
        SimpleDialogOption(
          onPressed: () => Navigator.pop(dialog, name),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text(name, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
          ),
        ),
    ],
  ),
);

/// Makes the [changes] that [askLabels] gave to one thread.
Future<void> changeLabels(MailApi api, String threadId, Map<String, bool> changes) async {
  for (final change in changes.entries) {
    await api.act(threadId, change.value ? 'add_label' : 'remove_label', label: change.key);
  }
}

/// What takes [changes] back on a thread that had the labels [before]. A label
/// that it had already stays on.
Map<String, bool> reverseOf(Map<String, bool> changes, List<String> before) {
  final reverse = <String, bool>{};
  for (final change in changes.entries) {
    final hadLabel = before.contains(change.key);
    if (hadLabel != change.value) reverse[change.key] = hadLabel;
  }
  return reverse;
}

class _LabelsDialog extends StatefulWidget {
  const _LabelsDialog({required this.names, required this.labelsOfThreads});
  final List<String> names;
  final List<List<String>> labelsOfThreads;

  @override
  State<_LabelsDialog> createState() => _LabelsDialogState();
}

class _LabelsDialogState extends State<_LabelsDialog> {
  late final _names = [...widget.names];
  final _changes = <String, bool>{};
  final _newName = TextEditingController();

  @override
  void dispose() {
    _newName.dispose();
    super.dispose();
  }

  /// Null when only some of the threads have the label.
  bool? _isOnNow(String name) {
    final count = widget.labelsOfThreads.where((labels) => labels.contains(name)).length;
    if (count == 0) return false;
    return count == widget.labelsOfThreads.length ? true : null;
  }

  void _toggle(String name) {
    final isOn = _changes.containsKey(name) ? _changes[name] : _isOnNow(name);
    final wanted = isOn != true;
    setState(() {
      if (wanted == _isOnNow(name)) {
        _changes.remove(name);
      } else {
        _changes[name] = wanted;
      }
    });
  }

  /// Puts the typed label on the threads. Gmail sees no difference between
  /// "trips" and "Trips", so one that is there already is used.
  void _addNew() {
    final typed = _newName.text.trim();
    if (typed.isEmpty) return;
    final known = _names.where((name) => name.toLowerCase() == typed.toLowerCase()).firstOrNull;
    final name = known ?? typed;
    setState(() {
      if (known == null) _names.add(name);
      if (_isOnNow(name) == true) {
        _changes.remove(name);
      } else {
        _changes[name] = true;
      }
      _newName.clear();
    });
  }

  void _done() {
    _addNew(); // a name that was typed but not added yet
    Navigator.pop(context, _changes.isEmpty ? null : _changes);
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Labels'),
    contentPadding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
    content: SizedBox(
      width: 360,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Flexible(child: ListView(shrinkWrap: true, children: [for (final name in _names) _row(name)])),
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 8, 4, 0),
            child: TextField(
              controller: _newName,
              maxLength: 200,
              textInputAction: TextInputAction.done,
              onSubmitted: (_) => _addNew(),
              decoration: InputDecoration(
                labelText: 'New label',
                counterText: '',
                suffixIcon: IconButton(tooltip: 'Add label', icon: const Icon(Icons.add), onPressed: _addNew),
              ),
            ),
          ),
        ],
      ),
    ),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
      FilledButton(onPressed: _done, child: const Text('Done')),
    ],
  );

  Widget _row(String name) => CheckboxListTile(
    tristate: true,
    value: _changes.containsKey(name) ? _changes[name] : _isOnNow(name),
    onChanged: (_) => _toggle(name),
    controlAffinity: ListTileControlAffinity.leading,
    title: Text(name, style: const TextStyle(fontWeight: FontWeight.w700)),
  );
}
