// Screens that could not load anything from home.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/settings.dart';
import 'package:kevinmail/ui/spam.dart';
import 'package:kevinmail/ui/thread.dart';

import 'review_fixes_test.dart' show pushScreen;

/// Home can't be reached for reading until [back].
class _Away extends FakeMailApi {
  bool back = false;
  void _check() {
    if (!back) throw Exception('timeout');
  }

  @override
  Future<Thread> thread(String threadId, {bool trash = false}) async {
    _check();
    return super.thread(threadId);
  }

  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async {
    _check();
    return super.threads(view);
  }

  @override
  Future<Settings> settings() async {
    _check();
    return super.settings();
  }
}

void main() {
  for (final (name, open, loaded) in <(String, Widget Function(MailApi), String)>[
    ('mail', (api) => ThreadScreen(api: api, threadId: 't_cabin'), '5 earlier messages'),
    ('Settings', (api) => SettingsScreen(api: api), 'Mail accounts'),
    ('Kevin/Spam', (api) => SpamScreen(api: api), 'Prize Center'),
  ]) {
    testWidgets('$name that did not load offers Try again and a way back', (tester) async {
      final api = _Away();
      await pushScreen(tester, open(api));
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.byType(BackButton), findsOneWidget);

      api.back = true;
      await tester.tap(find.text('Try again'));
      await tester.pumpAndSettle();
      expect(find.text(loaded), findsOneWidget);
    });
  }
}
