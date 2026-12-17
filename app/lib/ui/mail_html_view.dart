// The mail view: draws a page from mail_html.dart with nothing able to run
// or load. Android uses a locked WebView (android/.../MailHtmlView.kt), the
// web a sandboxed iframe. Elsewhere (tests) it shows the plain text.
export 'mail_html_view_io.dart' if (dart.library.js_interop) 'mail_html_view_web.dart';
