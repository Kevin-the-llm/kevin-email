// Scheduled: mail that waits at home for the time the person chose.
import 'dart:async';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'compose.dart';
import 'later.dart';
import 'look.dart';
import 'outbox_card.dart';
import 'widgets.dart';

class ScheduledScreen extends StatelessWidget {
  const ScheduledScreen({super.key, required this.api});
  final MailApi api;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: ScheduledView(
        api: api,
        onBack: () => Navigator.of(context).maybePop(),
        onCompose: (seed) => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => ComposeScreen(api: api, seed: seed),
          ),
        ),
      ),
    ),
  );
}

class ScheduledView extends StatefulWidget {
  const ScheduledView({super.key, required this.api, required this.onCompose, this.onBack});
  final MailApi api;
  final ValueChanged<ComposeSeed> onCompose;
  final VoidCallback? onBack;

  @override
  State<ScheduledView> createState() => _ScheduledViewState();
}

class _ScheduledViewState extends State<ScheduledView> {
  List<OutboxMail>? _mail;
  bool _failed = false;
  StreamSubscription<MailEvent>? _events;

  @override
  void initState() {
    super.initState();
    _load();
    _events = widget.api.events().listen((_) => _load());
  }

  @override
  void dispose() {
    _events?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    final waiting = await guarded(context, widget.api.outbox);
    if (!mounted) return;
    setState(() {
      _failed = waiting == null;
      _mail = waiting?.where((mail) => mail.isScheduled).toList() ?? _mail;
    });
  }

  Future<void> _edit(OutboxMail mail) async {
    final seed = await guarded(context, () => takeBack(widget.api, mail.id));
    if (!mounted) return;
    _load();
    if (seed != null) widget.onCompose(seed);
  }

  Future<void> _sendNow(OutboxMail mail) async {
    final isDone = await guarded(context, () async {
      await widget.api.sendNow(mail.id);
      return true;
    });
    if (!mounted) return;
    if (isDone != null) say(context, 'Sending…');
    _load();
  }

  Future<void> _changeTime(OutboxMail mail) async {
    final time = await askWhen(context, title: 'Send it', choices: sendChoices(mailNow().toLocal()));
    if (time == null || !mounted) return;
    final changed = await guarded(context, () => widget.api.reschedule(mail.id, time));
    if (!mounted) return;
    if (changed != null) say(context, 'Goes out ${laterTime(changed.sendAt)}');
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final mail = _mail;
    return Column(
      children: [
        SizedBox(
          height: 56,
          child: Row(
            children: [
              if (widget.onBack != null) BackButton(onPressed: widget.onBack) else const SizedBox(width: 16),
              Semantics(
                header: true,
                child: Text(
                  'Scheduled',
                  style: TextStyle(fontSize: 21, fontWeight: FontWeight.w800, color: context.mail.ink),
                ),
              ),
            ],
          ),
        ),
        Expanded(
          child: mail == null
              ? WaitingForHome(failed: _failed, onRetry: _load)
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(children: mail.isEmpty ? [_nothing()] : [for (final each in mail) _card(each)]),
                ),
        ),
      ],
    );
  }

  Widget _card(OutboxMail mail) => OutboxCard(
    key: ValueKey(mail.id),
    mail: mail,
    onEdit: () => _edit(mail),
    onSendNow: () => _sendNow(mail),
    onChangeTime: () => _changeTime(mail),
  );

  Widget _nothing() => Padding(
    padding: const EdgeInsets.all(40),
    child: Center(
      child: Text(
        'Nothing is scheduled.',
        style: TextStyle(color: context.mail.soft, fontWeight: FontWeight.w700),
      ),
    ),
  );
}
