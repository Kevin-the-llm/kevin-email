// Android's background side: MailService.kt keeps the app's one Flutter
// engine (and so the live connection) running while the app is closed,
// with the quiet "Kevin Email is on" notification Android asks for. There
// is no Google push: the server stays private and never talks to Google.
import 'dart:async';

import 'package:flutter/services.dart';

import 'channel.dart';

class Background {
  Background._() {
    if (onAndroid) platformChannel.setMethodCallHandler(_fromAndroid);
  }
  static final instance = Background._();

  final _opens = StreamController<String>.broadcast();

  /// What the person opened from a notification (a thread's id) or from a link in
  /// another Kevin app (a message's id). The screens go there.
  Stream<String> get openThread => _opens.stream;

  final _shares = StreamController<void>.broadcast();

  /// Another app shared something, which waits for SharedItems.take.
  Stream<void> get shareArrived => _shares.stream;

  /// Carries out a press on a notification's button (Archive, Mark as
  /// read, Reply). Home sets it once it can reach the mail service.
  Future<void> Function(String threadId, String action, {String? replyText})? onNotificationAction;

  /// True when the screens took the tap, so Android forgets it. With no
  /// listener yet, Android keeps it for [takeOpenThread].
  Future<Object?> _fromAndroid(MethodCall call) async {
    if (call.method == 'openThread' && call.arguments is String && _opens.hasListener) {
      _opens.add(call.arguments as String);
      return true;
    }
    if (call.method == 'shareArrived') {
      _shares.add(null);
      return true;
    }
    if (call.method == 'notificationAction') return _notificationAction(call.arguments);
    return false;
  }

  /// True once the press is carried out (or its failure shown). False when
  /// nothing can carry it out yet: Android keeps it until [actionsReady].
  Future<bool> _notificationAction(Object? arguments) async {
    final handler = onNotificationAction;
    if (handler == null || arguments is! Map) return false;
    final threadId = arguments['thread'];
    final action = arguments['action'];
    final replyText = arguments['text'];
    if (threadId is! String || action is! String) return true;
    await handler(threadId, action, replyText: replyText is String ? replyText : null);
    return true;
  }

  /// Tell Android that [onNotificationAction] is set, so it hands over the
  /// presses that came while the app was starting.
  Future<void> actionsReady() async {
    if (onAndroid) await platformChannel.invokeMethod<void>('notificationActionsReady');
  }

  /// The one that was opened before the screens were listening.
  Future<String?> takeOpenThread() async => onAndroid
      ? await platformChannel.invokeMethod<String>('takeOpenThread')
      : null;

  /// Keep the connection in the background. Call when signed in and the
  /// person has not turned notifications off.
  Future<void> keepOn() async {
    if (onAndroid) await platformChannel.invokeMethod<void>('backgroundOn');
  }

  /// Stop the background service (sign-out, or notifications turned off).
  Future<void> turnOff() async {
    if (onAndroid) await platformChannel.invokeMethod<void>('backgroundOff');
  }

  /// Facts about the phone for debug reports: Android version, model, app
  /// version, whether notifications are allowed, battery saver.
  Future<Map<String, Object?>> device() async {
    if (!onAndroid) return const {'platform': 'web'};
    final m = await platformChannel.invokeMapMethod<String, Object?>('device');
    return {'platform': 'android', ...?m};
  }
}
