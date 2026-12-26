// The web mail view: an iframe sandboxed with no allow-scripts, so nothing in
// the mail can run. allow-same-origin only lets the app read the page's
// height and links; with scripts off, the mail itself can't use it. The frame
// takes no pointer events, so scrolling over it scrolls the thread, and a tap
// is looked up in the page from here.
import 'dart:js_interop';

import 'package:flutter/material.dart';
import 'package:web/web.dart' as web;

/// A mail page, as tall as its content so the thread scrolls as one list.
class MailHtmlView extends StatefulWidget {
  const MailHtmlView({super.key, required this.page, required this.plainText, required this.onLink});

  /// The whole page, from mailPage() in mail_html.dart.
  final String page;

  /// Not used on the web; kept so both builds take the same arguments.
  final String plainText;

  /// Gets the address of a clicked link.
  final ValueChanged<String> onLink;

  @override
  State<MailHtmlView> createState() => _MailHtmlViewState();
}

class _MailHtmlViewState extends State<MailHtmlView> {
  double _height = 120;
  web.HTMLIFrameElement? _frame;
  bool _overLink = false;

  void _fill(Object element) {
    final frame = element as web.HTMLIFrameElement;
    _frame = frame;
    frame.setAttribute('sandbox', 'allow-same-origin');
    frame.setAttribute('referrerpolicy', 'no-referrer');
    frame.style.border = '0';
    frame.style.width = '100%';
    frame.style.height = '100%';
    // Wheel and touch go to whatever is under the pointer. Let them reach
    // Flutter so the thread scrolls; selection in the frame is off.
    frame.style.pointerEvents = 'none';
    frame.addEventListener('load', ((web.Event _) => _measure(frame)).toJS);
    frame.srcdoc = widget.page.toJS;
  }

  void _measure(web.HTMLIFrameElement frame) {
    final page = frame.contentDocument?.documentElement;
    if (page == null || !mounted) return;
    _shrinkToFit(frame);
    final height = page.scrollHeight.toDouble();
    if (height > 0 && height != _height) setState(() => _height = height);
  }

  /// Shrinks a page that is still wider than its frame, so nothing is cut off.
  void _shrinkToFit(web.HTMLIFrameElement frame) {
    final page = frame.contentDocument?.documentElement;
    final body = frame.contentDocument?.body;
    if (page == null || body == null) return;
    if (page.clientWidth <= 0 || page.scrollWidth <= page.clientWidth) return;
    final zoom = page.clientWidth / page.scrollWidth;
    body.style.setProperty('zoom', zoom.toStringAsFixed(3));
  }

  /// The address of the link at [position] in the page, or null.
  String? _linkAt(Offset position) {
    final page = _frame?.contentDocument;
    final link = page?.elementFromPoint(position.dx, position.dy)?.closest('a[href]');
    if (link == null) return null;
    return (link as web.HTMLAnchorElement).href;
  }

  void _openLinkAt(Offset position) {
    final address = _linkAt(position);
    if (address != null) widget.onLink(address);
  }

  /// Shows the hand over a link, as any page does.
  void _pointAt(Offset position) {
    final overLink = _linkAt(position) != null;
    if (overLink != _overLink) setState(() => _overLink = overLink);
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: _height,
      child: MouseRegion(
        cursor: _overLink ? SystemMouseCursors.click : MouseCursor.defer,
        onHover: (event) => _pointAt(event.localPosition),
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTapUp: (details) => _openLinkAt(details.localPosition),
          // The view would claim every tap before the detector sees it.
          child: IgnorePointer(
            child: HtmlElementView.fromTagName(
              // A new page (pictures shown) gets a new frame.
              key: ValueKey(widget.page),
              tagName: 'iframe',
              onElementCreated: _fill,
            ),
          ),
        ),
      ),
    );
  }
}
