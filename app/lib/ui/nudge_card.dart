// A nudge in For you: mail the person sent that nobody answered, with a
// follow-up from Kevin. Its button only opens Compose; the person sends.
import 'package:flutter/material.dart';

import '../data/models.dart';
import 'look.dart';
import 'report.dart';
import 'widgets.dart';

class NudgeCard extends StatelessWidget {
  const NudgeCard({super.key, required this.nudge, required this.onWrite, required this.onDismiss});
  final Nudge nudge;
  final VoidCallback onWrite, onDismiss;

  String get _recipients => nudge.to.map((person) => person.shown).join(', ');

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: KevinCard(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const KevinOctopus(),
                const SizedBox(width: 12),
                Expanded(child: _words(context)),
                ReportKevinButton(feature: 'Nudge', kevinWords: '${nudge.why}\n${nudge.text}'),
              ],
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                AccentButton(label: 'Write follow-up', onPressed: onWrite),
                SoftButton(label: 'Dismiss', onPressed: onDismiss),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _words(BuildContext context) {
    final colors = context.mail;
    final subject = nudge.subject.isEmpty ? '(no subject)' : nudge.subject;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'To: $_recipients, ${shortDate(nudge.sentAt)}',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: colors.chipInk),
        ),
        const SizedBox(height: 2),
        Text(
          subject,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: colors.ink),
        ),
        if (nudge.why.isNotEmpty) Text(nudge.why, style: TextStyle(fontSize: 13.5, color: colors.soft)),
        const SizedBox(height: 6),
        Text('“${nudge.text}”', style: TextStyle(fontSize: 14, height: 1.35, color: colors.ink)),
      ],
    );
  }
}
