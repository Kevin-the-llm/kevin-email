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

  /// Thread ids the person opened from a notification. The screens go there.
  Stream<String> get openThread => _opens.stream;

  /// True when the screens took the tap, so Android forgets it. With no
  /// listener yet, Android keeps it for [takeOpenThread].
  Future<Object?> _fromAndroid(MethodCall call) async {
    if (call.method == 'openThread' && call.arguments is String && _opens.hasListener) {
      _opens.add(call.arguments as String);
      return true;
    }
    return false;
  }

  /// A thread opened from a notification before the screens were listening.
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
