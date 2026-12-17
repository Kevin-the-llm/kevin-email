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
}
