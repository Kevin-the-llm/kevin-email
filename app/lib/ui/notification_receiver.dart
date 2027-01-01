// A tap on a new-mail notification opens that email.
import 'dart:async';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../platform/background.dart';
import 'thread.dart';

/// Opens the tapped thread over [child]. It is on screen only while the person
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
    _taps = Background.instance.notificationTapped.listen((_) => _openTapped());
    _openTapped();
  }

  @override
  void dispose() {
    _taps.cancel();
    super.dispose();
  }

  Future<void> _openTapped() async {
    final threadId = await Background.instance.takeOpenThread();
    if (threadId == null || !mounted) return;
    final route = MaterialPageRoute<void>(
      builder: (_) => ThreadScreen(api: widget.api, threadId: threadId),
    );
    await Navigator.of(context).push(route);
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
