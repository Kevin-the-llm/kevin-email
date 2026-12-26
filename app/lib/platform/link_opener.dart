// Opening a web link from a mail: in the phone's browser (Bridge.kt), or in
// a new tab in the web build.
import 'link_opener_android.dart' if (dart.library.js_interop) 'link_opener_web.dart' as impl;

/// Opens [address] outside the app. False when nothing could open it.
/// Tests put a fake here.
Future<bool> Function(Uri address) openInBrowser = impl.openInBrowser;
