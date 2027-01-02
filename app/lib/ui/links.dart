// Links in mail. A tap never opens one straight away: the person first sees
// where it really goes, because a link's words can name any site.
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import '../platform/app_log.dart';
import '../platform/link_opener.dart';
import 'compose.dart';
import 'look.dart';
import 'widgets.dart';

/// A web address in plain text. The same shape the server looks for
/// (_URL in sync/parser.py).
final _webAddress = RegExp(r'''\bhttps?://[^\s<>"')\]]+''', caseSensitive: false);

/// Marks that end a sentence, not the address before them.
final _sentenceEnd = RegExp(r'[.,;:!?]+$');

/// [address] as a web link that can be opened, or null for anything else.
Uri? webLink(String address) {
  final uri = Uri.tryParse(address.trim());
  if (uri == null || uri.host.isEmpty) return null;
  if (uri.scheme != 'https' && uri.scheme != 'http') return null;
  return uri;
}

/// The last two labels of a host or an address's domain, e.g. example.com.
/// Rough on purpose (no public-suffix list): it only decides when to warn.
String siteOf(String hostOrEmail) {
  final host = hostOrEmail.contains('@') ? hostOrEmail.split('@').last : hostOrEmail;
  final parts = host.toLowerCase().split('.').where((s) => s.isNotEmpty).toList();
  return parts.length <= 2 ? parts.join('.') : parts.sublist(parts.length - 2).join('.');
}

/// Something else to do than open a link.
class OtherChoice {
  const OtherChoice(this.label, this.run);
  final String label;
  final VoidCallback run;
}

/// Shows where [link] really goes, then opens it if the person says so.
/// [warning] is why they may not want to, and [other] what they can do instead.
Future<void> askThenOpen(
  BuildContext context, {
  required String title,
  required Uri link,
  String? warning,
  OtherChoice? other,
}) async {
  final wantsToOpen = await showDialog<bool>(
    context: context,
    builder: (_) => _LinkQuestion(title: title, link: link, warning: warning, other: other),
  );
  if (wantsToOpen != true) return;
  final opened = await openInBrowser(link);
  if (opened) return;
  logEvent('mail_link.not_opened');
  if (context.mounted) say(context, 'No app could open this link.');
}

class _LinkQuestion extends StatelessWidget {
  const _LinkQuestion({required this.title, required this.link, this.warning, this.other});
  final String title;
  final Uri link;
  final String? warning;
  final OtherChoice? other;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final warningStyle = TextStyle(color: p.dangerInk, fontWeight: FontWeight.w700);
    return AlertDialog(
      title: Text(title),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('This link goes to:'),
          const SizedBox(height: 4),
          SelectableText(link.host, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
          const SizedBox(height: 4),
          Text(
            link.toString(),
            maxLines: 3,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 12, color: p.soft),
          ),
          if (warning != null) ...[
            const SizedBox(height: 10),
            Text(warning!, style: warningStyle),
          ],
          if (link.scheme == 'http') ...[
            const SizedBox(height: 10),
            Text("This site isn't secure (http). Don't type a password there.", style: warningStyle),
          ],
        ],
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
        if (other != null)
          TextButton(
            onPressed: () {
              Navigator.pop(context, false);
              other!.run();
            },
            child: Text(other!.label),
          ),
        FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Open link')),
      ],
    );
  }
}

/// A tap on the link [address] in [message]'s body: a web link asks first,
/// an email address starts a new mail, anything else does nothing.
Future<void> openMailLink(BuildContext context, MailApi api, Message message, String address) async {
  final seed = mailtoSeed(address);
  if (seed != null) {
    final screen = MaterialPageRoute<void>(builder: (_) => ComposeScreen(api: api, seed: seed));
    await Navigator.of(context).push(screen);
    return;
  }
  final link = webLink(address);
  if (link == null) {
    logEvent('mail_link.not_a_web_link');
    return;
  }
  await askThenOpen(context, title: 'Open this link?', link: link, warning: linkWarning(message, link));
}

/// Why [link] in [message] may be a trick, or null when nothing says so.
String? linkWarning(Message message, Uri link) {
  for (final known in message.links) {
    if (known.mismatch && _sameAddress(known.href, link)) {
      return "The link's words name a different site. Only go on if you expected this.";
    }
  }
  if (message.kevin.verdict == Verdict.spam) return 'Kevin thinks this mail is spam.';
  return null;
}

/// True when [href] from the mail is [link]. The mail view gives the address
/// the way a browser writes it, with a "/" for an empty path.
bool _sameAddress(String href, Uri link) {
  final known = webLink(href);
  if (known == null) return false;
  return _withPath(known) == _withPath(link);
}

Uri _withPath(Uri address) => address.path.isEmpty ? address.replace(path: '/') : address;

/// The mail a mailto: link starts, or null when [address] isn't one that
/// can be read. The person sees it all before anything is sent.
ComposeSeed? mailtoSeed(String address) {
  final uri = Uri.tryParse(address.trim());
  if (uri == null || uri.scheme != 'mailto') return null;
  try {
    final to = <Address>[];
    for (final part in uri.path.split(',')) {
      final email = Uri.decodeComponent(part).trim();
      if (email.isNotEmpty) to.add(Address(email: email, name: ''));
    }
    // In a mailto: link a "+" is a plus sign, not a space (RFC 6068).
    final fields = Uri.splitQueryString(uri.query.replaceAll('+', '%2B'));
    return ComposeSeed(to: to, subject: fields['subject'] ?? '', body: fields['body'] ?? '');
  } on ArgumentError {
    return null;
  } on FormatException {
    return null;
  }
}

/// A plain-text body whose web addresses can be tapped.
class LinkedText extends StatefulWidget {
  const LinkedText(this.text, {super.key, required this.onLink, this.style});
  final String text;
  final ValueChanged<String> onLink;
  final TextStyle? style;

  @override
  State<LinkedText> createState() => _LinkedTextState();
}

class _LinkedTextState extends State<LinkedText> {
  final List<TapGestureRecognizer> _taps = [];
  List<TextSpan> _spans = const [];

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _makeSpans();
  }

  @override
  void didUpdateWidget(LinkedText oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.text != widget.text) _makeSpans();
  }

  @override
  void dispose() {
    _dropTaps();
    super.dispose();
  }

  void _dropTaps() {
    for (final tap in _taps) {
      tap.dispose();
    }
    _taps.clear();
  }

  /// Splits the text into plain parts and links.
  void _makeSpans() {
    _dropTaps();
    final spans = <TextSpan>[];
    var plainStart = 0;
    for (final match in _webAddress.allMatches(widget.text)) {
      final address = match.group(0)!.replaceFirst(_sentenceEnd, '');
      if (webLink(address) == null) continue;
      spans.add(TextSpan(text: widget.text.substring(plainStart, match.start)));
      spans.add(_linkSpan(address));
      plainStart = match.start + address.length;
    }
    spans.add(TextSpan(text: widget.text.substring(plainStart)));
    _spans = spans;
  }

  TextSpan _linkSpan(String address) {
    final tap = TapGestureRecognizer()..onTap = () => widget.onLink(address);
    _taps.add(tap);
    return TextSpan(
      text: address,
      recognizer: tap,
      style: TextStyle(color: context.mail.chipInk, decoration: TextDecoration.underline),
    );
  }

  @override
  Widget build(BuildContext context) {
    return SelectableText.rich(TextSpan(children: _spans), style: widget.style);
  }
}
