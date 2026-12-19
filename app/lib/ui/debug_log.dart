// "Send debug logs": the app's own log goes to the home server, which asks
// Kevin what went wrong and keeps the report for whoever debugs it. The log
// never holds mail words, addresses or subjects (platform/app_log.dart),
// and the person sees every line before it goes.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import '../platform/app_log.dart';
import '../platform/background.dart';
import 'look.dart';
import 'widgets.dart';

/// The app version and platform a report carries.
typedef ReportFacts = ({String appVersion, String platform});

/// The facts for this phone or browser. Tests put a fake here.
Future<ReportFacts> Function() reportFacts = _deviceFacts;

Future<ReportFacts> _deviceFacts() async {
  final device = await Background.instance.device();
  final appVersion = device['app']?.toString() ?? 'unknown';
  if (device['platform'] != 'android') {
    return (appVersion: appVersion, platform: 'web');
  }
  return (appVersion: appVersion, platform: 'android ${device['android']} ${device['model']}');
}

class DebugLogScreen extends StatefulWidget {
  const DebugLogScreen({super.key, required this.api, this.reason = 'manual', this.log});
  final MailApi api;

  /// manual, or crash when the person came from "Send a crash report?".
  final String reason;

  /// The log to send. Null means the app's own (tests pass another).
  final AppLog? log;

  @override
  State<DebugLogScreen> createState() => _DebugLogScreenState();
}

class _DebugLogScreenState extends State<DebugLogScreen> {
  final _note = TextEditingController();
  late final List<String> _lines = (widget.log ?? AppLog.instance).lines;
  bool _sending = false;
  bool _showLines = false;
  DebugReport? _sent;

  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    setState(() => _sending = true);
    final facts = await reportFacts();
    if (!mounted) return;
    final note = _note.text.trim();
    final sent = await guarded(
      context,
      () => widget.api.sendDebugReport(
        reason: widget.reason,
        appVersion: facts.appVersion,
        platform: facts.platform,
        note: note.isEmpty ? null : note,
        lines: _lines,
      ),
    );
    if (!mounted) return;
    setState(() {
      _sending = false;
      _sent = sent;
    });
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final sent = _sent;
    return Scaffold(
      appBar: AppBar(title: const Text('Send debug logs')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.only(bottom: 24),
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
              child: Text(
                "This sends Kevin Email's own log to your home server, so Kevin can look for what went wrong. "
                'It never holds your mail, addresses or subjects.',
                style: TextStyle(fontSize: 14, color: p.ink),
              ),
            ),
            if (sent == null) ..._beforeSending() else _kevinsAnswer(sent),
          ],
        ),
      ),
    );
  }

  /// The note, the lines to look over, and Send.
  List<Widget> _beforeSending() {
    final p = context.mail;
    return [
      Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16),
        child: TextField(
          controller: _note,
          maxLength: 1000,
          maxLines: 3,
          minLines: 1,
          enabled: !_sending,
          decoration: const InputDecoration(
            labelText: 'What happened? (optional)',
            hintText: "Don't paste mail here",
          ),
        ),
      ),
      TextButton(
        onPressed: () => setState(() => _showLines = !_showLines),
        child: Text(_showLines ? 'Hide the log' : 'Show what will be sent (${_lines.length} lines)'),
      ),
      if (_showLines)
        MailCard(
          padding: const EdgeInsets.all(12),
          child: SelectableText(
            _lines.isEmpty ? 'The log is empty.' : _lines.join('\n'),
            style: TextStyle(fontFamily: 'monospace', fontSize: 11, color: p.ink),
          ),
        ),
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 0),
        child: Row(
          children: [
            AccentButton(
              label: _sending ? 'Kevin is looking…' : 'Send',
              icon: Icons.send,
              onPressed: _sending || _lines.isEmpty ? null : _send,
            ),
            if (_sending) ...[
              const SizedBox(width: 16),
              SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2, color: p.accent)),
            ],
          ],
        ),
      ),
    ];
  }

  /// What Kevin said about the report, or why he couldn't say.
  Widget _kevinsAnswer(DebugReport sent) {
    final p = context.mail;
    final analysis = sent.analysis;
    final words = analysis ?? sent.analysisError ?? "Kevin couldn't look at it.";
    return MailCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const KevinOctopus(size: 28),
              const SizedBox(width: 10),
              Text(
                analysis == null ? 'Sent' : 'Kevin says',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w800, color: p.ink),
              ),
            ],
          ),
          const SizedBox(height: 10),
          SelectableText(words, style: TextStyle(fontSize: 14, color: p.ink)),
          const SizedBox(height: 10),
          Text(
            'The log is saved on your home server as ${sent.id}.',
            style: TextStyle(fontSize: 12.5, color: p.soft),
          ),
        ],
      ),
    );
  }
}

/// Asks once, after a crash, whether to send the log. Opens the send screen
/// on yes. Either way it isn't asked again until the next crash.
Future<void> offerCrashReport(BuildContext context, MailApi api, {AppLog? log}) async {
  final appLog = log ?? AppLog.instance;
  if (!appLog.crashPending) return;
  final send = await showDialog<bool>(
    context: context,
    builder: (dialogContext) => AlertDialog(
      title: const Text('Something went wrong in Kevin Email'),
      content: const Text(
        'The app hit an error or stopped. Send the debug log to your home server so Kevin can look at what went wrong? '
        'It holds no mail, and you can look it over first.',
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Not now')),
        FilledButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Look it over')),
      ],
    ),
  );
  await appLog.crashAnswered();
  if (send != true || !context.mounted) return;
  await Navigator.of(context).push(
    MaterialPageRoute<void>(builder: (_) => DebugLogScreen(api: api, reason: 'crash', log: appLog)),
  );
}
