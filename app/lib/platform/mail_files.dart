// Opening and saving the files that came with a mail: by Android
// (AttachmentFiles.kt), or by the browser in the web build.
import 'dart:typed_data';

import 'mail_files_android.dart' if (dart.library.js_interop) 'mail_files_web.dart' as impl;

/// How opening or saving a file ended.
enum FileOutcome { done, cancelled, noApp, refused, failed }

abstract class MailFiles {
  /// False in a browser, which can only save.
  bool get canOpen;

  /// Shows the file in another app on the phone.
  Future<FileOutcome> open(String name, String contentType, Uint8List bytes);

  /// Saves the file where the person chooses.
  Future<FileOutcome> save(String name, String contentType, Uint8List bytes);
}

/// This build's way. Tests put a fake here.
MailFiles mailFiles = impl.createMailFiles();
