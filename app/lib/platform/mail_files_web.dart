// The browser's side of mail_files.dart: a normal download.
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

import 'mail_files.dart';

MailFiles createMailFiles() => WebMailFiles();

class WebMailFiles implements MailFiles {
  @override
  bool get canOpen => false;

  @override
  Future<FileOutcome> open(String name, String contentType, Uint8List bytes) => save(name, contentType, bytes);

  @override
  Future<FileOutcome> save(String name, String contentType, Uint8List bytes) async {
    // Always "some bytes": the browser must save a stranger's page, not run it.
    final blob = web.Blob([bytes.toJS].toJS, web.BlobPropertyBag(type: 'application/octet-stream'));
    final address = web.URL.createObjectURL(blob);
    final link = web.HTMLAnchorElement()
      ..href = address
      ..download = name;
    link.click();
    web.URL.revokeObjectURL(address);
    return FileOutcome.done;
  }
}
