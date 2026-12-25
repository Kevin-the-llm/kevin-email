// The Android mail view: a WebView with JavaScript, network and files off
// (android/.../MailHtmlView.kt). Off Android, as in tests, the plain text.
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';

import '../platform/app_log.dart';
import '../platform/channel.dart';
import 'look.dart';

const _viewType = 'io.github.kevin_the_llm.kevinmail/mail_html';

/// A page that hasn't given a height the view can be drawn at by then
/// shows as plain text, so the mail is never stuck behind a blank box.
const _heightWait = Duration(seconds: 5);

/// The tallest the view may be, in screen pixels. The WebView sits in the
/// window itself (hybrid composition), so there is no buffer of its size to
/// run out of; this only stops a runaway page.
const _tallestInScreenPixels = 200000;

/// A mail page, as tall as its content so the thread scrolls as one list.
class MailHtmlView extends StatefulWidget {
  const MailHtmlView({super.key, required this.page, required this.plainText});

  /// The whole page, from mailPage() in mail_html.dart.
  final String page;

  /// Shown where there is no locked WebView (tests).
  final String plainText;

  @override
  State<MailHtmlView> createState() => _MailHtmlViewState();
}

class _MailHtmlViewState extends State<MailHtmlView> {
  double _height = 120;
  bool _heightKnown = false;
  bool _showPlainText = !onAndroid;
  Timer? _heightTimer;

  @override
  void dispose() {
    _heightTimer?.cancel();
    super.dispose();
  }

  /// A new page (pictures shown) gets a new view, so it gets its own wait.
  @override
  void didUpdateWidget(MailHtmlView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.page == widget.page) return;
    _heightTimer?.cancel();
    _heightKnown = false;
    _showPlainText = !onAndroid;
  }

  void _listenForHeight(int viewId) {
    _heightKnown = false;
    final channel = MethodChannel('$_viewType/$viewId');
    channel.setMethodCallHandler((call) async {
      if (call.method != 'height' || !mounted) return;
      final height = (call.arguments as num).toDouble();
      if (height <= 0) return;
      // Before any right height, a too-tall one may be a bad early measure:
      // wait for a better one. After one, the page really grew past drawing.
      if (_tooTall(height)) {
        logEvent('mail_view.too_tall', {'height': height.round()});
        if (_heightKnown) setState(() => _showPlainText = true);
        return;
      }
      _heightKnown = true;
      if (height != _height) setState(() => _height = height);
    });
    _heightTimer?.cancel();
    _heightTimer = Timer(_heightWait, _fallBackIfNoHeight);
  }

  /// True when a view [height] logical pixels tall can't be drawn.
  bool _tooTall(double height) {
    final pixelsPerLogical = MediaQuery.devicePixelRatioOf(context);
    return height * pixelsPerLogical > _tallestInScreenPixels;
  }

  void _fallBackIfNoHeight() {
    if (mounted && !_heightKnown) setState(() => _showPlainText = true);
  }

  @override
  Widget build(BuildContext context) {
    if (_showPlainText) {
      return SelectableText(
        widget.plainText,
        style: TextStyle(fontSize: 15, height: 1.5, color: context.mail.ink),
      );
    }
    return SizedBox(
      height: _height,
      child: PlatformViewLink(
        // A new page (pictures shown) needs a new view: the old one can't reload.
        key: ValueKey(widget.page),
        viewType: _viewType,
        surfaceFactory: _surface,
        onCreatePlatformView: _createView,
      ),
    );
  }

  /// Where Flutter shows the WebView. No gesture recognizers, so a drag over
  /// the mail scrolls the thread and a tap does nothing. AndroidViewSurface,
  /// not the plain one: it sets up how touches reach the view.
  Widget _surface(BuildContext context, PlatformViewController controller) {
    return AndroidViewSurface(
      controller: controller as AndroidViewController,
      gestureRecognizers: const <Factory<OneSequenceGestureRecognizer>>{},
      hitTestBehavior: PlatformViewHitTestBehavior.opaque,
    );
  }

  /// Makes the WebView in hybrid composition: Android puts it straight into
  /// the window. The default mode copies it into one picture buffer as tall
  /// as the mail, and a long mail is taller than a buffer can be.
  PlatformViewController _createView(PlatformViewCreationParams params) {
    final controller = PlatformViewsService.initExpensiveAndroidView(
      id: params.id,
      viewType: _viewType,
      layoutDirection: TextDirection.ltr,
      creationParams: {'html': widget.page},
      creationParamsCodec: const StandardMessageCodec(),
      onFocus: () => params.onFocusChanged(true),
    );
    controller.addOnPlatformViewCreatedListener(params.onPlatformViewCreated);
    controller.addOnPlatformViewCreatedListener(_listenForHeight);
    controller.create();
    return controller;
  }
}
