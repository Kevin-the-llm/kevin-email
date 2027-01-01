// The invitation in a message, as Kevin Calendar at home reads it. Yes, Maybe
// and No put it in the calendar and tell the organizer.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import '../platform/app_log.dart';
import 'look.dart';
import 'widgets.dart';

/// When an event is, in the words and the clock of the phone.
String invitationWhen(BuildContext context, Invitation invitation) {
  final words = MaterialLocalizations.of(context);
  final start = DateTime.parse(invitation.start);
  var end = DateTime.parse(invitation.end);
  if (invitation.allDay) {
    // The end is the day after the last one.
    end = DateTime(end.year, end.month, end.day - 1);
    if (!end.isAfter(start)) return words.formatFullDate(start);
    return '${words.formatMediumDate(start)} to ${words.formatMediumDate(end)}';
  }
  final startTime = TimeOfDay.fromDateTime(start).format(context);
  final endTime = TimeOfDay.fromDateTime(end).format(context);
  if (DateUtils.isSameDay(start, end)) return '${words.formatFullDate(start)}, $startTime to $endTime';
  return '${words.formatMediumDate(start)}, $startTime to ${words.formatMediumDate(end)}, $endTime';
}

class InvitationCard extends StatefulWidget {
  const InvitationCard({super.key, required this.api, required this.messageId});
  final MailApi api;
  final String messageId;

  @override
  State<InvitationCard> createState() => _InvitationCardState();
}

class _InvitationCardState extends State<InvitationCard> {
  Invitation? _invitation;
  bool _isSending = false;
  bool _hasNote = false;
  final _note = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  /// The card is an extra: without the calendar, the file is still there.
  Future<void> _load() async {
    try {
      final found = await widget.api.invitation(widget.messageId);
      if (mounted) setState(() => _invitation = found);
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {
      logEvent('invitation.not_loaded');
    }
  }

  Future<void> _answer(String answer) async {
    setState(() => _isSending = true);
    final note = _hasNote ? _note.text.trim() : '';
    final isSent = await guarded(context, () async {
      await widget.api.answerInvitation(widget.messageId, answer, note: note);
      return true;
    });
    if (!mounted) return;
    setState(() => _isSending = false);
    if (isSent == null) return;
    setState(() => _hasNote = false);
    _note.clear();
    say(context, 'Your answer was sent.');
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final invitation = _invitation;
    if (invitation == null) return const SizedBox.shrink();
    final colors = context.mail;
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: colors.chip,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: colors.tintEdge),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            _headline(invitation),
            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: colors.chipInk),
          ),
          const SizedBox(height: 4),
          Text(
            invitation.title.isEmpty ? '(no title)' : invitation.title,
            style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800, color: colors.ink),
          ),
          for (final detail in _details(invitation))
            Text(detail, style: TextStyle(fontSize: 14, height: 1.4, color: colors.ink)),
          if (_canAnswer(invitation)) ..._question(invitation),
        ],
      ),
    );
  }

  String _headline(Invitation invitation) {
    if (invitation.isOutdated) return 'A newer email about this event came since';
    final organizer = invitation.organizer;
    switch (invitation.method) {
      case 'REQUEST':
        if (organizer == null) return 'Invitation';
        return '${organizer.shown} invites you';
      case 'CANCEL':
        return 'This event was cancelled';
      case 'COUNTER':
        return 'A guest asks for another time';
      default:
        return _guestAnswer(invitation);
    }
  }

  /// What a guest answered to the person's own invitation.
  String _guestAnswer(Invitation invitation) {
    if (invitation.guests.isEmpty) return 'An answer to your invitation';
    final guest = invitation.guests.first;
    return switch (guest.answer) {
      'accepted' => '${guest.address.shown} said yes',
      'tentative' => '${guest.address.shown} said maybe',
      'declined' => '${guest.address.shown} said no',
      _ => '${guest.address.shown} has not answered yet',
    };
  }

  List<String> _details(Invitation invitation) {
    final zone = invitation.timeZone;
    final isAnswer = invitation.method == 'REPLY';
    final guestCount = invitation.guests.length;
    return [
      invitationWhen(context, invitation),
      if (zone != null) '${zone.split('/').last.replaceAll('_', ' ')} time',
      if (invitation.isRepeating) 'Repeats',
      if (invitation.location.isNotEmpty) invitation.location,
      if (!isAnswer && guestCount > 1) '$guestCount guests',
      if (isAnswer)
        for (final guest in invitation.guests)
          if (guest.note.isNotEmpty) '"${guest.note}"',
    ];
  }

  bool _canAnswer(Invitation invitation) => invitation.method == 'REQUEST' && !invitation.isOutdated;

  List<Widget> _question(Invitation invitation) => [
    const SizedBox(height: 10),
    Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        _answerButton(invitation, 'Yes', 'accepted'),
        _answerButton(invitation, 'Maybe', 'tentative'),
        _answerButton(invitation, 'No', 'declined'),
        if (!_hasNote) TextButton(onPressed: () => setState(() => _hasNote = true), child: const Text('Add a note')),
      ],
    ),
    if (_hasNote)
      Padding(
        padding: const EdgeInsets.only(top: 10),
        child: TextField(
          controller: _note,
          maxLength: 500,
          maxLines: null,
          decoration: const InputDecoration(labelText: 'Note, sent with your answer'),
        ),
      ),
  ];

  Widget _answerButton(Invitation invitation, String label, String answer) {
    final isChosen = invitation.myAnswer == answer;
    return Semantics(
      selected: isChosen,
      child: SoftButton(label: label, selected: isChosen, onPressed: _isSending ? null : () => _answer(answer)),
    );
  }
}
