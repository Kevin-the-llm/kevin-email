// Blocked senders: whose new mail goes to Kevin/Spam, and the way to let it
// in again. Opened from Settings.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'look.dart';
import 'unwanted.dart';
import 'widgets.dart';

class BlockedSendersScreen extends StatefulWidget {
  const BlockedSendersScreen({super.key, required this.api});
  final MailApi api;

  @override
  State<BlockedSendersScreen> createState() => _BlockedSendersScreenState();
}

class _BlockedSendersScreenState extends State<BlockedSendersScreen> {
  List<BlockedSender>? _senders;
  bool _failed = false;
  bool _needsNewerHome = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final senders = await guarded(context, _read);
    if (!mounted) return;
    setState(() {
      _failed = senders == null;
      _senders = senders ?? _senders;
    });
  }

  Future<List<BlockedSender>> _read() async {
    try {
      return await widget.api.blockedSenders();
    } on NotBuiltYet {
      _needsNewerHome = true;
      return const [];
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 640),
          child: Column(
            children: [
              ScreenTitle('Blocked senders', onBack: () => Navigator.of(context).maybePop()),
              Expanded(
                child: _senders == null ? WaitingForHome(failed: _failed, onRetry: _load) : _list(_senders!),
              ),
            ],
          ),
        ),
      ),
    ),
  );

  Widget _list(List<BlockedSender> senders) {
    if (_needsNewerHome) return const EmptyNote(needsNewerHome);
    if (senders.isEmpty) {
      return const EmptyNote('You block nobody. To block someone, open their mail and choose Block in its menu.');
    }
    return ListView(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
          child: Text(
            'New mail from these addresses goes to Kevin/Spam.',
            style: TextStyle(fontSize: 13, color: context.mail.soft),
          ),
        ),
        for (final sender in senders) _row(sender),
      ],
    );
  }

  Widget _row(BlockedSender sender) {
    final address = Address(email: sender.email);
    return ListTile(
      leading: Avatar(address, size: 36),
      title: Text(sender.email, style: const TextStyle(fontWeight: FontWeight.w700)),
      subtitle: Text('Blocked ${shortDate(sender.blockedAt)}'),
      trailing: SoftButton(
        label: 'Unblock',
        onPressed: () => unblockSender(context, widget.api, address, onChanged: _load),
      ),
    );
  }
}
