// A tap on a new-mail notification opens its email.
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/platform/channel.dart';
import 'package:kevinmail/ui/thread.dart';

import 'helpers.dart';

void main() {
  /// The thread that Android keeps until it is taken, as Bridge.kt does.
  String? tappedThread;

  setUp(() {
    tappedThread = null;
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(platformChannel, (call) async {
      if (call.method != 'takeOpenThread') throw MissingPluginException();
      final thread = tappedThread;
      tappedThread = null;
      return thread;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(platformChannel, null));
  });

  Future<void> tapNotification(WidgetTester tester, String threadId) async {
    tappedThread = threadId;
    await tester.binding.defaultBinaryMessenger.handlePlatformMessage(
      platformChannel.name,
      platformChannel.codec.encodeMethodCall(const MethodCall('notificationTapped')),
      null,
    );
    await tester.pumpAndSettle();
  }

  String openThread(WidgetTester tester) => tester.widget<ThreadScreen>(find.byType(ThreadScreen)).threadId;

  for (final size in [phone, desktop]) {
    testWidgets('a tap while the app is open opens the email, $size', (tester) async {
      final api = await pumpApp(tester, size: size);
      final thread = (await api.threads(MailView.inbox)).threads.first;
      await tapNotification(tester, thread.id);
      expect(openThread(tester), thread.id);
      expect(screenText(tester), contains(thread.subject));
    });
  }

  testWidgets('a tap that started the app opens the email once', (tester) async {
    tappedThread = 't_cabin';
    await pumpApp(tester);
    expect(openThread(tester), 't_cabin');
    expect(tappedThread, isNull);
  });

  testWidgets('a tap before sign-in waits for it', (tester) async {
    tappedThread = 't_cabin';
    await pumpApp(tester, signedIn: false);
    expect(find.byType(ThreadScreen), findsNothing);
    await tester.pumpWidget(const SizedBox());
    await pumpApp(tester);
    expect(openThread(tester), 't_cabin');
  });
}
