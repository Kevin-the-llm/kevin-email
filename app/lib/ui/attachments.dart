// One file that came with a mail: tap it to open it, or save it.
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import '../platform/mail_files.dart';
import 'look.dart';
import 'widgets.dart';

class AttachmentRow extends StatefulWidget {
  const AttachmentRow({super.key, required this.api, required this.messageId, required this.attachment});

  /// Null where a message is only shown, with nothing to tap.
  final MailApi? api;
  final String messageId;
  final Attachment attachment;

  @override
  State<AttachmentRow> createState() => _AttachmentRowState();
}

class _AttachmentRowState extends State<AttachmentRow> {
  bool _working = false;

  /// Gets the file from home and hands it to [use].
  Future<void> _get(Future<FileOutcome> Function(String name, String contentType, Uint8List bytes) use) async {
    final api = widget.api;
    if (api == null || _working) return;
    final file = widget.attachment;
    setState(() => _working = true);
    final bytes = await guarded(context, () => api.attachment(widget.messageId, file.id));
    // Someone who left the message does not want a file to pop up later.
    if (!mounted) return;
    if (bytes == null) {
      setState(() => _working = false);
      return;
    }
    final outcome = await use(file.filename, file.contentType, bytes);
    if (!mounted) return;
    setState(() => _working = false);
    final words = _words(outcome, saving: use == mailFiles.save);
    if (words != null) say(context, words);
  }

  static String? _words(FileOutcome outcome, {required bool saving}) => switch (outcome) {
    FileOutcome.done => saving ? 'Saved' : null,
    FileOutcome.cancelled => null,
    FileOutcome.noApp => 'No app on this phone can open this file. You can save it.',
    FileOutcome.refused => "Kevin Email doesn't open apps that come by mail.",
    FileOutcome.failed => saving ? 'The file could not be saved.' : 'The file could not be opened.',
  };

  @override
  Widget build(BuildContext context) {
    final colors = context.mail;
    final file = widget.attachment;
    final canGet = widget.api != null;
    return InkWell(
      onTap: canGet ? () => _get(mailFiles.canOpen ? mailFiles.open : mailFiles.save) : null,
      borderRadius: BorderRadius.circular(12),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 48),
        child: Row(
          children: [
            Icon(Icons.description_outlined, size: 20, color: colors.soft),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                file.filename,
                style: TextStyle(fontWeight: FontWeight.w700, color: colors.ink),
              ),
            ),
            Text('${(file.size / 1024).ceil()} KB', style: TextStyle(fontSize: 12, color: colors.soft)),
            if (_working)
              Padding(
                padding: const EdgeInsets.all(14),
                child: SizedBox.square(
                  dimension: 20,
                  child: CircularProgressIndicator(strokeWidth: 2, color: colors.accent),
                ),
              )
            else if (canGet)
              IconButton(
                tooltip: 'Save ${file.filename}',
                onPressed: () => _get(mailFiles.save),
                icon: const Icon(Icons.download_outlined),
              ),
          ],
        ),
      ),
    );
  }
}
