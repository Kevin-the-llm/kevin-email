// A tap on a new-mail notification, or on a link in a task, opens that email.
import 'dart:async';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../platform/emails_to_open.dart';
import 'thread.dart';
import 'widgets.dart';

/// Opens the asked email over [child]. It is on screen only while the person
/// is signed in, so a tap before that waits for it.
class NotificationReceiver extends StatefulWidget {
  const NotificationReceiver({super.key, required this.api, required this.child});
  final MailApi api;
  final Widget child;

  @override
  State<NotificationReceiver> createState() => _NotificationReceiverState();
}

class _NotificationReceiverState extends State<NotificationReceiver> {
  late final StreamSubscription<void> _taps;

  @override
  void initState() {
    super.initState();
    _taps = emailsToOpen.arrived.listen((_) => _openTapped());
    _openTapped();
  }

  @override
  void dispose() {
    _taps.cancel();
    super.dispose();
  }

  Future<void> _openTapped() async {
    final id = await emailsToOpen.take();
    if (id == null || !mounted) return;
    final threadId = await _threadOf(id);
    if (threadId == null || !mounted) return;
    final route = MaterialPageRoute<void>(
      builder: (_) => ThreadScreen(api: widget.api, threadId: threadId),
    );
    await Navigator.of(context).push(route);
  }

  /// A link names a message. Null when its email is gone, which the person is told.
  Future<String?> _threadOf(String id) async {
    if (!id.startsWith('m_')) return id;
    return guarded(context, () => widget.api.threadOfMessage(id));
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
