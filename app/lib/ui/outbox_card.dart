// A message that did not go out as it should have, above the list of mail.
import 'package:flutter/material.dart';

import '../data/models.dart';
import 'look.dart';
import 'widgets.dart';

class OutboxCard extends StatelessWidget {
  const OutboxCard({super.key, required this.mail, required this.onEdit, required this.onSendNow});
  final OutboxMail mail;

  /// Takes it back and opens it in Compose.
  final VoidCallback onEdit;
  final VoidCallback onSendNow;

  bool get _isUnclear => mail.state == OutboxState.unclear;

  String get _title {
    if (_isUnclear) return 'This may have been sent';
    if (mail.state == OutboxState.failed) return 'Not sent';
    return 'Not sent yet, next try at ${clockTime(mail.sendAt)}';
  }

  @override
  Widget build(BuildContext context) {
    final colors = context.mail;
    final subject = mail.subject.isEmpty ? '(no subject)' : mail.subject;
    final recipients = mail.to.isEmpty ? '' : 'To: ${mail.to.map((person) => person.shown).join(', ')}';
    return Padding(
      padding: const EdgeInsets.only(top: 8, bottom: 4),
      child: MailCard(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.error_outline, size: 18, color: colors.danger),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    _title,
                    style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: colors.danger),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              subject,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: colors.ink),
            ),
            if (recipients.isNotEmpty)
              Text(
                recipients,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 13, color: colors.soft),
              ),
            if (mail.problem.isNotEmpty) Text(mail.problem, style: TextStyle(fontSize: 13.5, color: colors.soft)),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                SoftButton(label: _isUnclear ? 'Put in Drafts' : 'Edit', onPressed: onEdit),
                SoftButton(label: _isUnclear ? 'Send again' : 'Try now', onPressed: onSendNow),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
