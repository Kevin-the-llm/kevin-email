// Turns a message's sanitized HTML (body_html) into the page the mail view
// draws. The server already removed scripts, forms and remote loads; this
// adds a second wall: a CSP that lets the page load nothing but data: URLs.
//
// Pictures are put in as data: URLs fetched through the home server. They
// are counted the way the server counts them (api/images.py): every <img>
// with a data-remote-src or a cid: src, in document order.

import 'dart:convert';

/// The CSP of every mail page: no scripts, no network, inline styles and
/// data: pictures only.
const mailPagePolicy = "default-src 'none'; style-src 'unsafe-inline'; img-src data:";

/// The picture types the app puts into a page. The same raster-only list as
/// the server's, so an SVG can never get in.
const pictureTypes = {
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/avif',
  'image/bmp',
  'image/x-icon',
  'image/vnd.microsoft.icon',
};

/// The sanitizer writes every tag itself, with each attribute value quoted
/// and escaped, so a '>' can't sit inside one and this finds whole tags.
final _imgTag = RegExp(r'<img\b[^>]*>');
final _cidSource = RegExp(r' src="cid:[^"]*"');

/// One picture of a message: its place in the server's count, and whether
/// it comes from the sender's server (remote) or the mail itself (inline).
class MailPicture {
  const MailPicture(this.index, {required this.remote});
  final int index;
  final bool remote;
}

/// The pictures of [bodyHtml], in the server's order.
List<MailPicture> picturesIn(String bodyHtml) {
  final pictures = <MailPicture>[];
  for (final match in _imgTag.allMatches(bodyHtml)) {
    final tag = match.group(0)!;
    if (_isRemote(tag)) {
      pictures.add(MailPicture(pictures.length, remote: true));
    } else if (_isInline(tag)) {
      pictures.add(MailPicture(pictures.length, remote: false));
    }
  }
  return pictures;
}

bool _isRemote(String imgTag) => imgTag.contains(' data-remote-src="');

bool _isInline(String imgTag) => _cidSource.hasMatch(imgTag);

/// [bodyHtml] with each picture in [dataUrls] (by index) shown. Pictures not
/// in it stay blank.
String htmlWithPictures(String bodyHtml, Map<int, String> dataUrls) {
  var index = 0;
  return bodyHtml.replaceAllMapped(_imgTag, (match) {
    final tag = match.group(0)!;
    if (!_isRemote(tag) && !_isInline(tag)) return tag;
    final dataUrl = dataUrls[index];
    index++;
    if (dataUrl == null || !isSafeDataUrl(dataUrl)) return tag;
    return _withSource(tag, dataUrl);
  });
}

/// The img tag with its src set to [dataUrl] (a cid: src is replaced).
String _withSource(String imgTag, String dataUrl) {
  final withoutCid = imgTag.replaceFirst(_cidSource, '');
  return withoutCid.replaceFirst('<img', '<img src="$dataUrl"');
}

/// True for a base64 data: URL of an allowed picture type. Nothing else can
/// go into an attribute, so a bad server answer can't break out of it.
bool isSafeDataUrl(String dataUrl) {
  final comma = dataUrl.indexOf(',');
  if (comma < 0 || !dataUrl.startsWith('data:')) return false;
  final header = dataUrl.substring('data:'.length, comma);
  if (!header.endsWith(';base64')) return false;
  final contentType = header.substring(0, header.length - ';base64'.length);
  if (!pictureTypes.contains(contentType)) return false;
  return RegExp(r'^[A-Za-z0-9+/]*={0,2}$').hasMatch(dataUrl.substring(comma + 1));
}

/// CSS units measured from the viewport's height. The mail view grows to fit
/// its page, so a style in one of these grows with it, without end.
const viewportHeightUnits = {
  'vh', 'svh', 'lvh', 'dvh',
  'vb', 'svb', 'lvb', 'dvb',
  'vmin', 'svmin', 'lvmin', 'dvmin',
  'vmax', 'svmax', 'lvmax', 'dvmax',
  // With no container around them, container units fall back to the viewport.
  'cqh', 'cqb', 'cqmin', 'cqmax',
};

/// The sanitizer escapes '<' in text and quotes and escapes every attribute,
/// so these find only real tags and whole style values.
final _startTag = RegExp(r'<[a-z][^>]*>');
final _styleAttribute = RegExp(r' style="([^"]*)"');
final _numberWithUnit = RegExp(r'\d([a-zA-Z]+)');

/// [bodyHtml] with every inline style declaration that uses a viewport height
/// unit taken out, so the page's height can't depend on the view's height.
String withoutViewportHeights(String bodyHtml) {
  return bodyHtml.replaceAllMapped(_startTag, (match) => _tagWithoutViewportHeights(match.group(0)!));
}

/// One start tag with its style's viewport height declarations taken out.
/// A tag whose style has none is left exactly as it was.
String _tagWithoutViewportHeights(String tag) {
  return tag.replaceFirstMapped(_styleAttribute, (match) {
    // Split the real CSS, not the escaped text: "&quot;" holds a ';'.
    final style = _unescapeAttribute(match.group(1)!);
    if (!_usesViewportHeight(style)) return match.group(0)!;
    final kept = <String>[];
    for (final declaration in style.split(';')) {
      final trimmed = declaration.trim();
      if (trimmed.isEmpty || _usesViewportHeight(trimmed)) continue;
      kept.add(trimmed);
    }
    if (kept.isEmpty) return '';
    final escaped = const HtmlEscape(HtmlEscapeMode.attribute).convert(kept.join('; '));
    return ' style="$escaped"';
  });
}

/// [value] with the entities the server's html.escape writes turned back
/// into the letters they stand for.
String _unescapeAttribute(String value) {
  return value
      .replaceAll('&quot;', '"')
      .replaceAll('&#x27;', "'")
      .replaceAll('&lt;', '<')
      .replaceAll('&gt;', '>')
      .replaceAll('&amp;', '&');
}

/// True when [declaration] has a length in a viewport height unit.
bool _usesViewportHeight(String declaration) {
  for (final match in _numberWithUnit.allMatches(declaration)) {
    final unit = match.group(1)!.toLowerCase();
    if (viewportHeightUnits.contains(unit)) return true;
  }
  return false;
}

/// Widths in pixels up to this fit on any phone and are left alone.
const _widestThatAlwaysFits = 300;

/// Padding and margins in pixels up to this are left alone.
const _largestSmallSpace = 30;

/// A pixel length. Not a negative one: min() can't follow a minus sign.
final _pixelLength = RegExp(r'(?<![\w.-])(\d+(?:\.\d+)?)px');
final _widthAttribute = RegExp(r' width="(\d+)"');

/// [bodyHtml] with fixed widths capped at the screen's width, and large
/// padding and margins at a tenth of it. On a wide screen nothing changes.
/// max-width can't do this: inside a table cell, max-width: 100% lets a 600px
/// table push the whole page to 600px, off center and cut off.
String withWidthsCapped(String bodyHtml) {
  return bodyHtml.replaceAllMapped(_startTag, (match) => _tagWithWidthsCapped(match.group(0)!));
}

/// One start tag with its widths capped. A tag with nothing too wide is left
/// exactly as it was.
String _tagWithWidthsCapped(String tag) {
  final styleMatch = _styleAttribute.firstMatch(tag);
  final style = styleMatch == null ? '' : _unescapeAttribute(styleMatch.group(1)!);
  final declarations = <String>[];
  var changed = false;
  var hasWidth = false;
  for (final declaration in style.split(';')) {
    final trimmed = declaration.trim();
    if (trimmed.isEmpty) continue;
    final capped = _cappedDeclaration(trimmed);
    if (capped != trimmed) changed = true;
    if (trimmed.startsWith('width:')) hasWidth = true;
    declarations.add(capped);
  }
  final tableWidth = _wideTableWidth(tag);
  if (tableWidth != null && !hasWidth) {
    declarations.add('width: min(${tableWidth}px, 100vw)');
    changed = true;
  }
  if (!changed) return tag;

  final escaped = const HtmlEscape(HtmlEscapeMode.attribute).convert(declarations.join('; '));
  final newStyle = ' style="$escaped"';
  if (styleMatch == null) return tag.replaceFirst('>', '$newStyle>');
  return tag.replaceRange(styleMatch.start, styleMatch.end, newStyle);
}

/// The width="..." of a table too wide for a phone, or null. Cells don't need
/// it: a cell shrinks when its table does.
int? _wideTableWidth(String tag) {
  if (!tag.startsWith('<table')) return null;
  final match = _widthAttribute.firstMatch(tag);
  if (match == null) return null;
  final width = int.tryParse(match.group(1)!);
  if (width == null || width <= _widestThatAlwaysFits) return null;
  return width;
}

/// [declaration] with its pixel lengths capped, when it sets a width or space.
String _cappedDeclaration(String declaration) {
  if (declaration.startsWith('width:')) {
    return _withLengthsCapped(declaration, _widestThatAlwaysFits, '100vw');
  }
  if (declaration.startsWith('padding') || declaration.startsWith('margin')) {
    return _withLengthsCapped(declaration, _largestSmallSpace, '10vw');
  }
  return declaration;
}

/// [declaration] with each pixel length over [leftAlone] at most [cap].
String _withLengthsCapped(String declaration, int leftAlone, String cap) {
  return declaration.replaceAllMapped(_pixelLength, (match) {
    final length = match.group(0)!;
    if (double.parse(match.group(1)!) <= leftAlone) return length;
    return 'min($length, $cap)';
  });
}

/// A whole tag, or a run of text with no space in it that is too long for a
/// narrow column: a pasted address or a code, never a price.
final _tagOrLongWord = RegExp(r'<[^>]*>|[^<\s]{25,}');

/// [bodyHtml] with each very long word allowed to break anywhere. A cell is
/// as wide as its longest word, so one long code would widen the whole page,
/// and the views would shrink the mail until nobody could read it.
String withLongWordsBreakable(String bodyHtml) {
  return bodyHtml.replaceAllMapped(_tagOrLongWord, (match) {
    final tagOrWord = match.group(0)!;
    if (tagOrWord.startsWith('<')) return tagOrWord;
    return '<span style="overflow-wrap: anywhere">$tagOrWord</span>';
  });
}

/// The phone never zooms the page out. A mail wider than the phone made it
/// zoom out, which made the page taller than the view, so the view grew,
/// and grew again, until it was too tall to draw.
const mailPageViewport =
    'width=device-width, initial-scale=1, minimum-scale=1, maximum-scale=1, user-scalable=no';

const _foldedQuote = 'blockquote.gmail_quote{display:none;}';

/// Whether [bodyHtml] quotes an earlier message, as Gmail and this app do.
bool hasQuote(String bodyHtml) => bodyHtml.contains('<blockquote class="gmail_quote"');

/// The whole page for the mail view: [bodyHtml] inside a document with the
/// mail CSP, a phone-width viewport, and styles that keep wide mail inside.
/// The views shrink what is still too wide, such as a row that can't wrap.
/// MailHtmlView.kt finds the bare `<body>` tag to do that, so keep it bare.
/// With [foldsQuote], what the mail quotes is left out.
String mailPage(String bodyHtml, {bool foldsQuote = false}) {
  final fitted = withWidthsCapped(withoutViewportHeights(bodyHtml));
  final body = withLongWordsBreakable(fitted);
  return '<!DOCTYPE html><html><head><meta charset="utf-8">'
      '<meta http-equiv="Content-Security-Policy" content="$mailPagePolicy">'
      '<meta name="viewport" content="$mailPageViewport">'
      '<style>'
      'html,body{margin:0;padding:0;height:auto;background:#fff;color:#222;}'
      'body{font-family:sans-serif;font-size:15px;line-height:1.45;'
      'overflow-wrap:break-word;padding:4px 2px;}'
      '*{min-width:0 !important;max-width:100% !important;}'
      'img{height:auto;}'
      // Only links and very long words break anywhere: in a narrow cell it
      // would split a price over three lines.
      'a{color:#17616B;overflow-wrap:anywhere;}'
      // On a phone, padding counts inside a box's width, not on top of it.
      '@media (max-width:600px){*{box-sizing:border-box !important;}}'
      '${foldsQuote ? _foldedQuote : ''}'
      '</style></head><body>$body</body></html>';
}
