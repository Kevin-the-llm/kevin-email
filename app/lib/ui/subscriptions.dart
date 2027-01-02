// Subscriptions: who sends the person newsletters and other list mail, the
// most frequent first, with a way out of each. SubscriptionsView is shared by
// the phone screen and the web layout's right pane.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'look.dart';
import 'search.dart';
import 'unwanted.dart';
import 'widgets.dart';

class SubscriptionsScreen extends StatelessWidget {
  const SubscriptionsScreen({super.key, required this.api});
  final MailApi api;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: SubscriptionsView(
        api: api,
        onBack: () => Navigator.of(context).maybePop(),
        onOpenSender: (sender) => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => SearchScreen(api: api, from: sender),
          ),
        ),
      ),
    ),
  );
}

class SubscriptionsView extends StatefulWidget {
  const SubscriptionsView({super.key, required this.api, required this.onOpenSender, this.onBack});
  final MailApi api;

  /// Shows all mail from a sender.
  final ValueChanged<Address> onOpenSender;
  final VoidCallback? onBack;

  @override
  State<SubscriptionsView> createState() => _SubscriptionsViewState();
}

class _SubscriptionsViewState extends State<SubscriptionsView> {
  SubscriptionList? _list;
  bool _failed = false;
  bool _needsNewerHome = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (!mounted) return;
    final list = await guarded(context, _read);
    if (!mounted) return;
    setState(() {
      _failed = list == null;
      _list = list ?? _list;
    });
  }

  Future<SubscriptionList> _read() async {
    try {
      return await widget.api.subscriptions();
    } on NotBuiltYet {
      _needsNewerHome = true;
      return const SubscriptionList(subscriptions: [], days: 0);
    }
  }

  @override
  Widget build(BuildContext context) => Column(
    children: [
      ScreenTitle('Subscriptions', onBack: widget.onBack),
      Expanded(
        child: _list == null
            ? WaitingForHome(failed: _failed, onRetry: _load)
            : RefreshIndicator(
                onRefresh: _load,
                child: ListView(children: _children(_list!)),
              ),
      ),
    ],
  );

  List<Widget> _children(SubscriptionList list) {
    if (_needsNewerHome) return const [EmptyNote(needsNewerHome)];
    if (list.subscriptions.isEmpty) {
      return [EmptyNote('No newsletters or other list mail in the last ${list.days} days.')];
    }
    return [
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
        child: Text(
          'Who sent you newsletters and other list mail in the last ${list.days} days.',
          style: TextStyle(fontSize: 13, color: context.mail.soft),
        ),
      ),
      for (final subscription in list.subscriptions) _row(subscription),
    ];
  }

  Widget _row(Subscription subscription) {
    final sender = subscription.sender;
    return ListTile(
      leading: Avatar(sender, size: 40),
      title: Text(
        sender.shown,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: const TextStyle(fontWeight: FontWeight.w700),
      ),
      subtitle: Text(_about(subscription)),
      trailing: _button(subscription),
      onTap: () => widget.onOpenSender(sender),
    );
  }

  String _about(Subscription subscription) {
    if (subscription.isBlocked) return 'Blocked. New mail goes to Kevin/Spam.';
    final unsubscribedAt = subscription.unsubscribedAt;
    if (unsubscribedAt != null) return 'Unsubscribed ${shortDate(unsubscribedAt)}';
    final count = subscription.recentCount;
    final emails = count == 1 ? '1 email' : '$count emails';
    return '$emails. Latest: ${shortDate(subscription.lastDate)}';
  }

  /// Null for a sender that was asked to stop: there is nothing left to do.
  Widget? _button(Subscription subscription) {
    final sender = subscription.sender;
    if (subscription.isBlocked) {
      return SoftButton(
        label: 'Unblock',
        onPressed: () => unblockSender(context, widget.api, sender, onChanged: _load),
      );
    }
    if (subscription.unsubscribedAt != null) return null;
    return SoftButton(
      label: 'Unsubscribe',
      onPressed: () => unsubscribeFrom(
        context,
        widget.api,
        accountId: subscription.accountId,
        sender: sender,
        onChanged: _load,
      ),
    );
  }
}
