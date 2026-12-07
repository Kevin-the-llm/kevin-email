// Kevin Email. For now the app runs on FakeMailApi's sample mail; wiring in
// the real client (lib/platform/home.dart) is the next step. Screens are in ui/.
import 'package:flutter/material.dart';

import 'data/fake_mail_api.dart';
import 'data/mail_api.dart';
import 'ui/app.dart';

void main() => runApp(KevinMailApp(api: FakeMailApi()));

class KevinMailApp extends StatelessWidget {
  const KevinMailApp({super.key, required this.api});

  final MailApi api;

  @override
  Widget build(BuildContext context) => MailApp(api: api);
}
