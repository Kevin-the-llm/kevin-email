// Notifications, shown by Android (Notifier.kt). The web build shows none.
import 'dart:typed_data';

import 'channel.dart';

abstract class MailNotifier {
  /// Show (or replace) the notification for [threadId]. Its picture is
  /// [logo] (PNG) when there is one, else [letter] in a coloured circle,
  /// else none.
  Future<void> show(
      {required String threadId, required String title, required String text, Uint8List? logo, String? letter});
  Future<void> cancel(String threadId);

  /// Ask for the right to notify (Android 13 and newer). True if allowed.
  Future<bool> ask();
}

class AndroidNotifier implements MailNotifier {
  const AndroidNotifier();

  @override
  Future<void> show(
          {required String threadId, required String title, required String text, Uint8List? logo, String? letter}) =>
      platformChannel.invokeMethod<void>('notify',
          {'thread': threadId, 'title': title, 'text': text, 'logo': logo, 'letter': letter});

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
  Future<void> show(
      {required String threadId, required String title, required String text, Uint8List? logo, String? letter}) async {}
  @override
  Future<void> cancel(String threadId) async {}
  @override
  Future<bool> ask() async => false;
}
