// The name and the signature that go out with an account's mail.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'look.dart';
import 'widgets.dart';

class SenderScreen extends StatefulWidget {
  const SenderScreen({super.key, required this.api, required this.account});
  final MailApi api;

  /// An account of a server that has a name and a signature for it.
  final Account account;

  @override
  State<SenderScreen> createState() => _SenderScreenState();
}

class _SenderScreenState extends State<SenderScreen> {
  late final _name = TextEditingController(text: widget.account.senderName);
  late final _signature = TextEditingController(text: widget.account.signature);
  bool _isSaving = false;

  @override
  void dispose() {
    _name.dispose();
    _signature.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    setState(() => _isSaving = true);
    final saved = await guarded(
      context,
      () => widget.api.saveSender(widget.account.id, name: _name.text.trim(), signature: _signature.text.trim()),
    );
    if (!mounted) return;
    setState(() => _isSaving = false);
    if (saved != null) Navigator.of(context).pop(saved);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Name and signature')),
    body: SafeArea(
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 600),
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              Text('For mail from ${widget.account.email}', style: TextStyle(color: context.mail.soft)),
              const SizedBox(height: 16),
              TextField(
                controller: _name,
                maxLength: 100,
                textCapitalization: TextCapitalization.words,
                decoration: const InputDecoration(
                  labelText: 'Your name',
                  helperText: 'What people see as the sender.',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 16),
              TextField(
                controller: _signature,
                maxLength: 2000,
                minLines: 4,
                maxLines: null,
                textCapitalization: TextCapitalization.sentences,
                decoration: const InputDecoration(
                  labelText: 'Signature',
                  helperText: 'Goes under every email you write. Leave it empty for none.',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
              ),
              const SizedBox(height: 16),
              Align(
                alignment: Alignment.centerRight,
                child: AccentButton(label: 'Save', onPressed: _isSaving ? null : _save),
              ),
            ],
          ),
        ),
      ),
    ),
  );
}
