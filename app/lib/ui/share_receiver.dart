// "Share" in another app, then Kevin Email: a new email with the shared words
// filled in and the shared files attached, as in Gmail.
import 'dart:async';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../platform/shared_items.dart';
import 'compose.dart';
import 'outgoing_files.dart';

/// Opens Compose over [child] for each item shared. It is on screen only while
/// the person is signed in, so an item shared before that waits for it.
class ShareReceiver extends StatefulWidget {
  const ShareReceiver({super.key, required this.api, required this.child});
  final MailApi api;
  final Widget child;

  @override
  State<ShareReceiver> createState() => _ShareReceiverState();
}

class _ShareReceiverState extends State<ShareReceiver> {
  late final StreamSubscription<void> _arrivals;

  @override
  void initState() {
    super.initState();
    _arrivals = sharedItems.arrived.listen((_) => _openWaiting());
    _openWaiting();
  }

  @override
  void dispose() {
    _arrivals.cancel();
    super.dispose();
  }

  Future<void> _openWaiting() async {
    final item = await sharedItems.take();
    if (item == null || !mounted) return;
    final route = MaterialPageRoute<String>(
      builder: (_) => ComposeScreen(api: widget.api, seed: seedForShared(item)),
    );
    final ending = await Navigator.of(context).push(route);
    // Null when sign-in closed it: the person is still needed here.
    if (ending != null) await sharedItems.finish(ending);
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

/// The new email that [item] starts.
ComposeSeed seedForShared(SharedItem item) => ComposeSeed(
  to: TypedRecipients.read(item.to.join(', ')).addresses,
  cc: TypedRecipients.read(item.cc.join(', ')).addresses,
  // A subject is one line, and other apps can share more.
  subject: item.subject.replaceAll(RegExp(r'\s+'), ' ').trim(),
  body: item.text,
  files: [for (final file in item.files) _fileToAttach(file)],
  isShared: true,
);

FileToAttach _fileToAttach(SharedFile file) => FileToAttach(
  name: file.name,
  size: file.size,
  read: () => sharedItems.read(file, maxBytes: maxAttachedBytes),
);
