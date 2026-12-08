// Notifications, shown by Android (Notifier.kt). The web build shows none.
import 'channel.dart';

abstract class MailNotifier {
  /// Show (or replace) the notification for [threadId].
  Future<void> show({required String threadId, required String title, required String text});
  Future<void> cancel(String threadId);

  /// Ask for the right to notify (Android 13 and newer). True if allowed.
  Future<bool> ask();
}

class AndroidNotifier implements MailNotifier {
  const AndroidNotifier();

  @override
  Future<void> show({required String threadId, required String title, required String text}) =>
      platformChannel.invokeMethod<void>(
          'notify', {'thread': threadId, 'title': title, 'text': text});

  @override
  Future<void> cancel(String threadId) =>
      platformChannel.invokeMethod<void>('cancelNotify', {'thread': threadId});

  @override
  Future<bool> ask() async =>
      await platformChannel.invokeMethod<bool>('askNotify') ?? false;
}

class NoNotifier implements MailNotifier {
  const NoNotifier();
  @override
  Future<void> show({required String threadId, required String title, required String text}) async {}
  @override
  Future<void> cancel(String threadId) async {}
  @override
  Future<bool> ask() async => false;
}
