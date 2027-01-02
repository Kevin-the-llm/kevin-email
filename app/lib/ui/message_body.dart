// A message's body with its real layout, and the Show images bar.
//
// Remote pictures stay off until the person taps Show images (or chose to
// always show the sender's). They come through the home server, so the
// sender never sees the phone. Inline pictures are part of the mail and
// tell nobody anything, so they load at once.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'links.dart';
import 'look.dart';
import 'mail_html.dart';
import 'mail_html_view.dart';
import 'widgets.dart';

/// How many pictures are fetched at the same time.
const _picturesAtOnce = 4;

class MessageBody extends StatefulWidget {
  const MessageBody({super.key, required this.api, required this.message});
  final MailApi api;

  /// A message with bodyHtml.
  final Message message;

  @override
  State<MessageBody> createState() => _MessageBodyState();
}

class _MessageBodyState extends State<MessageBody> {
  final Map<int, String> _pictures = {};
  bool _remoteShown = false;
  bool _loading = false;
  bool _somePicturesFailed = false;
  bool _isQuoteShown = false;
  late bool _alwaysFromSender = widget.message.showImages;
  String? _alwaysProblem;

  Message get _message => widget.message;
  String get _html => _message.bodyHtml ?? '';

  @override
  void initState() {
    super.initState();
    _loadPictures(remoteToo: _message.showImages);
  }

  /// Fetches the inline pictures, and the remote ones when [remoteToo], then
  /// redraws the page once with all of them.
  Future<void> _loadPictures({required bool remoteToo}) async {
    final wanted = <MailPicture>[];
    for (final picture in picturesIn(_html)) {
      if (_pictures.containsKey(picture.index)) continue;
      if (picture.remote && !remoteToo) continue;
      wanted.add(picture);
    }
    if (wanted.isEmpty) {
      if (remoteToo) setState(() => _remoteShown = true);
      return;
    }
    setState(() => _loading = true);
    final fetched = <int, String>{};
    var failures = 0;
    for (var start = 0; start < wanted.length; start += _picturesAtOnce) {
      final end = (start + _picturesAtOnce).clamp(0, wanted.length);
      final batch = wanted.sublist(start, end);
      final results = await Future.wait(batch.map(_fetchPicture));
      for (var i = 0; i < batch.length; i++) {
        final dataUrl = results[i];
        if (dataUrl == null) {
          failures++;
        } else {
          fetched[batch[i].index] = dataUrl;
        }
      }
    }
    if (!mounted) return;
    setState(() {
      _pictures.addAll(fetched);
      _loading = false;
      _somePicturesFailed = failures > 0;
      if (remoteToo) _remoteShown = true;
    });
  }

  /// One picture as a data: URL, or null when it couldn't be had.
  Future<String?> _fetchPicture(MailPicture picture) async {
    try {
      final image = await widget.api.messageImage(_message.id, picture.index);
      final dataUrl = image.dataUrl;
      return isSafeDataUrl(dataUrl) ? dataUrl : null;
    } catch (_) {
      return null;
    }
  }

  Future<void> _setAlways(bool always) async {
    setState(() => _alwaysProblem = null);
    try {
      await widget.api.setSenderImages(_message.id, always: always);
      if (mounted) setState(() => _alwaysFromSender = always);
    } on MailRefused catch (e) {
      if (mounted) setState(() => _alwaysProblem = e.message);
    } catch (_) {
      if (mounted) setState(() => _alwaysProblem = "Couldn't save that. Try again later.");
    }
  }

  /// Spam keeps its pictures behind a tap, with a word of warning.
  bool get _flaggedSpam => _message.kevin.verdict == Verdict.spam;

  /// "Always show" is offered only where the server would honour it.
  bool get _canAlwaysShow => _message.senderVerified && !_flaggedSpam;

  @override
  Widget build(BuildContext context) {
    final quotes = hasQuote(_html);
    final page = mailPage(htmlWithPictures(_html, _pictures), foldsQuote: quotes && !_isQuoteShown);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_message.remoteImages > 0) _picturesBar(context),
        MailHtmlView(
          page: page,
          plainText: _message.bodyText,
          onLink: (address) => openMailLink(context, widget.api, _message, address),
        ),
        if (quotes)
          QuoteToggle(isShown: _isQuoteShown, onTap: () => setState(() => _isQuoteShown = !_isQuoteShown)),
      ],
    );
  }

  Widget _picturesBar(BuildContext context) {
    final p = context.mail;
    final Widget content;
    if (_loading) {
      content = _barRow(context, Icons.image_outlined, 'Getting pictures through your home server…', null);
    } else if (!_remoteShown) {
      content = _hiddenRow(context);
    } else {
      content = _shownRow(context);
    }
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      decoration: BoxDecoration(color: p.chip, borderRadius: BorderRadius.circular(16)),
      child: content,
    );
  }

  Widget _hiddenRow(BuildContext context) {
    final count = _message.remoteImages;
    final pictures = count == 1 ? '1 picture is' : '$count pictures are';
    var words = '$pictures hidden so the sender can\'t tell you opened this.';
    if (_flaggedSpam) {
      words = 'Kevin thinks this is spam. Showing pictures can tell the sender you opened it.';
    }
    final button = TextButton(
      onPressed: () => _loadPictures(remoteToo: true),
      child: const Text('Show images'),
    );
    return _barRow(context, Icons.hide_image_outlined, words, button);
  }

  Widget _shownRow(BuildContext context) {
    var words = 'Pictures shown through your home server.';
    Widget? button;
    if (_alwaysFromSender) {
      words = 'Pictures from this sender always show.';
      button = TextButton(onPressed: () => _setAlways(false), child: const Text('Stop'));
    } else if (_canAlwaysShow) {
      final name = _message.from.shown.split(' ').first;
      button = TextButton(onPressed: () => _setAlways(true), child: Text('Always show from $name'));
    }
    // A failure matters more than the always-show note, so it wins.
    if (_somePicturesFailed) words = "Some pictures couldn't be loaded.";
    if (_alwaysProblem != null) words = _alwaysProblem!;
    return _barRow(context, Icons.image_outlined, words, button);
  }

  Widget _barRow(BuildContext context, IconData icon, String words, Widget? button) {
    final p = context.mail;
    return Row(
      children: [
        Icon(icon, size: 18, color: p.chipInk),
        const SizedBox(width: 8),
        Expanded(
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text(words, style: TextStyle(fontSize: 13, color: p.chipInk)),
          ),
        ),
        ?button,
      ],
    );
  }
}
