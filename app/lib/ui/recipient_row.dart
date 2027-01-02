// One row of recipients in Compose: To, Cc or Bcc.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'look.dart';
import 'recipient_suggestions.dart';

/// Who is in one row, and what is typed there and not added yet.
class RecipientField {
  RecipientField(this.label, this.chosen);
  final String label;
  List<Address> chosen;
  final input = TextEditingController();

  bool get isEmpty => chosen.isEmpty && input.text.trim().isEmpty;
}

/// The chips of a [RecipientField] and a box to add someone.
class RecipientRow extends StatelessWidget {
  const RecipientRow({
    super.key,
    required this.api,
    required this.field,
    required this.alreadyChosen,
    required this.onRemove,
    required this.onSuggested,
    required this.onEnter,
    this.trailing,
  });

  final MailApi api;
  final RecipientField field;

  /// Everyone the email goes to already, in any row. They are not suggested again.
  final List<Address> alreadyChosen;
  final ValueChanged<Address> onRemove, onSuggested;

  /// Enter in the box. Gets what picks the highlighted suggestion.
  final ValueChanged<VoidCallback> onEnter;

  /// At the end of the row.
  final Widget? trailing;

  @override
  Widget build(BuildContext context) => RecipientSuggestions(
    api: api,
    input: field.input,
    chosen: alreadyChosen,
    onChosen: onSuggested,
    builder: (focusNode, chooseHighlighted) => ComposeLine(
      label: field.label,
      trailing: trailing,
      child: Wrap(
        spacing: 6,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          for (final address in field.chosen) _chip(context, address),
          SizedBox(
            width: 180,
            child: TextField(
              key: ValueKey('${field.label} input'),
              controller: field.input,
              focusNode: focusNode,
              onEditingComplete: () => onEnter(chooseHighlighted),
              keyboardType: TextInputType.emailAddress,
              decoration: const InputDecoration(hintText: 'Add someone', isCollapsed: true, border: InputBorder.none),
            ),
          ),
        ],
      ),
    ),
  );

  /// One recipient, with a button to take them out.
  Widget _chip(BuildContext context, Address address) {
    final colors = context.mail;
    return InputChip(
      label: Text(
        address.shown,
        style: TextStyle(fontWeight: FontWeight.w700, color: colors.chipInk),
      ),
      backgroundColor: colors.chip,
      side: BorderSide(color: colors.tintEdge),
      shape: const StadiumBorder(),
      deleteButtonTooltipMessage: 'Remove ${address.shown}',
      onDeleted: () => onRemove(address),
    );
  }
}

/// A line at the top of Compose: its name, then what is in it.
class ComposeLine extends StatelessWidget {
  const ComposeLine({super.key, required this.label, required this.child, this.trailing});
  final String label;
  final Widget child;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final colors = context.mail;
    return Container(
      constraints: const BoxConstraints(minHeight: 48),
      padding: const EdgeInsets.symmetric(horizontal: 16),
      decoration: BoxDecoration(
        border: Border(bottom: BorderSide(color: colors.edge)),
      ),
      child: Row(
        children: [
          SizedBox(
            width: 64,
            child: Text(
              label,
              style: TextStyle(color: colors.soft, fontWeight: FontWeight.w700, fontSize: 14),
            ),
          ),
          Expanded(child: child),
          ?trailing,
        ],
      ),
    );
  }
}
