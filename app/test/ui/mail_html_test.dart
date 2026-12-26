import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/ui/mail_html.dart';

const pixel = 'data:image/png;base64,iVBORw0KGgo=';

// As the server's sanitizer writes it (server/kevinmail/sync/parser.py).
const sanitized = '<p>Hi</p>'
    '<img data-remote-src="https://news.example.com/top.png" alt="Top" />'
    '<img alt="nothing to show" />'
    '<img src="cid:att2" />'
    '<img data-remote-src="https://news.example.com/track.gif" width="1" />';

void main() {
  test('pictures are counted like the server counts them', () {
    final pictures = picturesIn(sanitized);
    expect(pictures.length, 3);
    expect(pictures[0].remote, isTrue);
    expect(pictures[1].remote, isFalse);
    expect(pictures[2].remote, isTrue);
    expect(pictures[2].index, 2);
  });

  test('only the fetched pictures get a source', () {
    final html = htmlWithPictures(sanitized, {1: pixel, 2: pixel});
    expect(html, contains('<img src="$pixel" data-remote-src="https://news.example.com/track.gif"'));
    expect(html, contains('<img src="$pixel" />'));
    expect(html, isNot(contains('cid:')));
    // The first remote picture was not fetched, so it still has no source.
    expect(html, contains('<img data-remote-src="https://news.example.com/top.png"'));
  });

  test('a data URL that is not a plain raster picture is refused', () {
    expect(isSafeDataUrl(pixel), isTrue);
    expect(isSafeDataUrl('data:image/svg+xml;base64,PHN2Zz4='), isFalse);
    expect(isSafeDataUrl('data:image/png;base64,abc" onerror="x'), isFalse);
    expect(isSafeDataUrl('https://news.example.com/top.png'), isFalse);
    final html = htmlWithPictures(sanitized, {0: 'data:image/png;base64,a"b'});
    expect(html, isNot(contains('a"b')));
  });

  test('the page lets nothing load but data: pictures', () {
    final page = mailPage('<p>Hi</p>');
    expect(page, contains(mailPagePolicy));
    expect(mailPagePolicy, contains("default-src 'none'"));
    expect(mailPagePolicy, isNot(contains('script-src')));
    expect(page, contains('<body><p>Hi</p></body>'));
  });

  test('styles sized by the view height are taken out, the rest kept', () {
    const body = '<div style="height: 100vh; color: red">Hi</div>'
        '<td style="padding-top: calc(50dvh - 10px)">x</td>'
        '<p style="min-height: 2vmin">y</p>'
        '<p style="width: 50vw; height: 300px">z</p>';
    final html = withoutViewportHeights(body);
    expect(html, contains('<div style="color: red">Hi</div>'));
    expect(html, contains('<td>x</td>'));
    expect(html, contains('<p>y</p>'));
    expect(html, contains('<p style="width: 50vw; height: 300px">z</p>'));
    expect(mailPage(body), isNot(contains('100vh')));
  });

  test('text that only looks like a style is left alone', () {
    const body = '<p>Write style="height: 100vh" to fill the screen</p>';
    expect(withoutViewportHeights(body), body);
  });

  test('quoted font names and other escaped letters come through whole', () {
    const untouched = '<p style="font-family: &quot;Segoe UI&quot;, Arial">x</p>';
    expect(withoutViewportHeights(untouched), untouched);
    const withHeight = '<div style="font-family: &quot;Segoe UI&quot;, Arial; height: 100vh">x</div>';
    expect(withoutViewportHeights(withHeight),
        '<div style="font-family: &quot;Segoe UI&quot;, Arial">x</div>');
  });

  test('a fixed-width table in a padded cell is capped at the screen', () {
    const orderMail = '<table width="100%"><tr><td style="padding: 0 80px">'
        '<table width="600" align="center"><tr><td>Thanks, Sam</td></tr></table>'
        '</td></tr></table>';
    expect(
        withWidthsCapped(orderMail),
        '<table width="100%"><tr><td style="padding: 0 min(80px, 10vw)">'
        '<table width="600" align="center" style="width: min(600px, 100vw)">'
        '<tr><td>Thanks, Sam</td></tr></table>'
        '</td></tr></table>');
    expect(mailPage(orderMail), contains('min(600px, 100vw)'));
  });

  test('a wide style is capped and the rest of it kept', () {
    const body = '<div style="font-family: &quot;Segoe UI&quot;; width: 640px; color: red">x</div>'
        '<table width="600" style="width: 580px"><tr><td>y</td></tr></table>';
    final html = withWidthsCapped(body);
    expect(html, contains('font-family: &quot;Segoe UI&quot;; width: min(640px, 100vw); color: red'));
    expect(html, contains('<table width="600" style="width: min(580px, 100vw)">'));
  });

  test('widths and spaces that fit a phone are left alone', () {
    const body = '<table width="300"><tr><td width="600" style="padding: 20px 30px">x</td></tr></table>'
        '<div style="width: 50%; margin: 0 -40px; max-width: 600px">y</div>'
        '<p>Write style="width: 900px" to make it wide</p>';
    expect(withWidthsCapped(body), body);
  });

  test('a very long word may break anywhere, and nothing else changes', () {
    final code = 'abc123' * 50;
    expect(withLongWordsBreakable('<td>Code: $code</td>'),
        '<td>Code: <span style="overflow-wrap: anywhere">$code</span></td>');
    const ordinary = '<img data-remote-src="https://news.example.com/a-long-picture-name.png" />'
        '<td>Total \$1,234.00</td>';
    expect(withLongWordsBreakable(ordinary), ordinary);
  });

  test('the shrinking view can find the body tag', () {
    expect('<body>'.allMatches(mailPage('<p>Hi</p>')).length, 1);
  });

  test('the page never zooms out and nothing in it is wider than the page', () {
    final page = mailPage('<div style="min-width: 600px">wide</div>');
    expect(page, contains('minimum-scale=1'));
    expect(page, contains('*{min-width:0 !important;max-width:100% !important;}'));
  });
}
