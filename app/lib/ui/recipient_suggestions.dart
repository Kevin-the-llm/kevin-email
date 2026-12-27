// The list of known contacts under the To field, which changes with every
// letter the person types.
import 'package:flutter/material.dart';

import '../data/contacts.dart';
import '../data/mail_api.dart';
import '../data/models.dart';
import '../platform/phone_contacts.dart';
import 'look.dart';
import 'widgets.dart';

/// Builds the row with the text field. The field must use [focusNode] and
/// call [chooseHighlighted] on Enter, which does nothing without suggestions.
typedef RecipientRowBuilder = Widget Function(FocusNode focusNode, VoidCallback chooseHighlighted);

class RecipientSuggestions extends StatefulWidget {
  const RecipientSuggestions({
    super.key,
    required this.api,
    required this.input,
    required this.chosen,
    required this.onChosen,
    required this.builder,
  });

  final MailApi api;

  /// What is typed in the field.
  final TextEditingController input;

  /// The recipients so far, who are not suggested again.
  final List<Address> chosen;

  /// The person picked a suggestion. The letters that found it are gone from [input].
  final ValueChanged<Address> onChosen;
  final RecipientRowBuilder builder;

  @override
  State<RecipientSuggestions> createState() => _RecipientSuggestionsState();
}

class _RecipientSuggestionsState extends State<RecipientSuggestions> {
  final _focusNode = FocusNode();
  List<Address> _mailed = const [];
  List<Address> _onPhone = const [];
  List<Address> _contacts = const [];
  bool _phoneAsked = false;

  @override
  void initState() {
    super.initState();
    _focusNode.addListener(_loadPhoneContacts);
    _loadMailedContacts();
  }

  @override
  void dispose() {
    _focusNode.dispose();
    super.dispose();
  }

  /// Without them the field still works, so a failure is not shown.
  Future<void> _loadMailedContacts() async {
    try {
      _mailed = await widget.api.contacts();
    } catch (_) {
      return;
    }
    _contacts = mergeContacts(_mailed, _onPhone);
  }

  /// Waits until the person goes to the field, so the phone's permission
  /// question comes when it makes sense.
  Future<void> _loadPhoneContacts() async {
    if (_phoneAsked || !_focusNode.hasFocus) return;
    _phoneAsked = true;
    _onPhone = await phoneContacts.read();
    _contacts = mergeContacts(_mailed, _onPhone);
  }

  Iterable<Address> _suggestions(TextEditingValue value) =>
      suggestContacts(_contacts, value.text.substring(_lastPartStart(value.text)), chosen: widget.chosen);

  /// Where the recipient being typed starts, after any earlier ones.
  int _lastPartStart(String text) => text.lastIndexOf(RegExp('[,;]')) + 1;

  @override
  Widget build(BuildContext context) => RawAutocomplete<Address>(
    textEditingController: widget.input,
    focusNode: _focusNode,
    optionsViewOpenDirection: OptionsViewOpenDirection.mostSpace,
    optionsBuilder: _suggestions,
    // What stays in the field after a pick: the recipients typed before it.
    displayStringForOption: (_) => widget.input.text.substring(0, _lastPartStart(widget.input.text)),
    onSelected: widget.onChosen,
    fieldViewBuilder: (context, input, focusNode, chooseHighlighted) => widget.builder(focusNode, chooseHighlighted),
    optionsViewBuilder: (context, choose, suggestions) => _SuggestionList(suggestions.toList(), choose),
  );
}

class _SuggestionList extends StatelessWidget {
  const _SuggestionList(this.suggestions, this.onChoose);
  final List<Address> suggestions;
  final ValueChanged<Address> onChoose;

  @override
  Widget build(BuildContext context) {
    final colors = context.mail;
    final highlighted = AutocompleteHighlightedOption.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 480),
        child: Material(
          color: colors.card,
          elevation: 6,
          clipBehavior: Clip.antiAlias,
          shape: RoundedRectangleBorder(
            side: BorderSide(color: colors.edge),
            borderRadius: BorderRadius.circular(16),
          ),
          child: ListView(
            padding: EdgeInsets.zero,
            shrinkWrap: true,
            children: [
              for (final (index, contact) in suggestions.indexed)
                _SuggestionRow(contact, isHighlighted: index == highlighted, onTap: () => onChoose(contact)),
            ],
          ),
        ),
      ),
    );
  }
}

class _SuggestionRow extends StatelessWidget {
  const _SuggestionRow(this.contact, {required this.isHighlighted, required this.onTap});
  final Address contact;
  final bool isHighlighted;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = context.mail;
    return ListTile(
      dense: true,
      selected: isHighlighted,
      selectedTileColor: colors.tint,
      leading: Avatar(contact, size: 32),
      title: Text(
        contact.shown,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: colors.ink),
      ),
      subtitle: contact.name.isEmpty
          ? null
          : Text(
              contact.email,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: 13, color: colors.soft),
            ),
      onTap: onTap,
    );
  }
}
