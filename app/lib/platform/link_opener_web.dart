// The browser's side of link_opener.dart.
import 'package:web/web.dart' as web;

Future<bool> openInBrowser(Uri address) async {
  // noopener and noreferrer: the site can't reach this page or learn its
  // address. With them the browser never says whether the tab opened.
  web.window.open(address.toString(), '_blank', 'noopener,noreferrer');
  return true;
}
