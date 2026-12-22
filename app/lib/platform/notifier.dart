// Notifications, shown by Android (Notifier.kt). The web build shows none.
import 'dart:typed_data';

import 'channel.dart';

/// The buttons a new-mail notification can have, as Gmail's
/// (lib/platform/notification_actions.dart carries them out).
const allActions = ['archive', 'read', 'reply'];

abstract class MailNotifier {
  /// Show (or replace) the notification for [threadId]. Its picture is
  /// [logo] (PNG) when there is one, else [letter] in a coloured circle,
  /// else none. [actions] names its buttons, from [allActions]. A [quiet]
  /// one makes no sound, for news about a notification that is already up.
  Future<void> show({
    required String threadId,
    required String title,
    required String text,
    Uint8List? logo,
    String? letter,
    List<String> actions = allActions,
    bool quiet = false,
  });
  Future<void> cancel(String threadId);

  /// Takes every notification down, also those from before a restart.
  Future<void> cancelAll();

  /// Ask for the right to notify (Android 13 and newer). True if allowed.
  Future<bool> ask();
}

class AndroidNotifier implements MailNotifier {
  const AndroidNotifier();

  @override
  Future<void> show({
    required String threadId,
    required String title,
    required String text,
    Uint8List? logo,
    String? letter,
    List<String> actions = allActions,
    bool quiet = false,
  }) =>
      platformChannel.invokeMethod<void>('notify', {
        'thread': threadId,
        'title': title,
        'text': text,
        'logo': logo,
        'letter': letter,
        'actions': actions,
        'quiet': quiet,
      });

  @override
  Future<void> cancel(String threadId) =>
      platformChannel.invokeMethod<void>('cancelNotify', {'thread': threadId});

  @override
  Future<void> cancelAll() => platformChannel.invokeMethod<void>('cancelAllNotify');

  @override
  Future<bool> ask() async =>
      await platformChannel.invokeMethod<bool>('askNotify') ?? false;
}

class NoNotifier implements MailNotifier {
  const NoNotifier();
  @override
  Future<void> show({
    required String threadId,
    required String title,
    required String text,
    Uint8List? logo,
    String? letter,
    List<String> actions = allActions,
    bool quiet = false,
  }) async {}
  @override
  Future<void> cancel(String threadId) async {}
  @override
  Future<void> cancelAll() async {}
  @override
  Future<bool> ask() async => false;
}
