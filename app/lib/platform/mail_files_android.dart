// Android's side of mail_files.dart.
import 'package:flutter/services.dart';

import 'channel.dart';
import 'mail_files.dart';

MailFiles createMailFiles() => AndroidMailFiles();

class AndroidMailFiles implements MailFiles {
  @override
  bool get canOpen => true;

  @override
  Future<FileOutcome> open(String name, String contentType, Uint8List bytes) =>
      _ask('openFile', name, contentType, bytes);

  @override
  Future<FileOutcome> save(String name, String contentType, Uint8List bytes) =>
      _ask('saveFile', name, contentType, bytes);

  /// Bridge.kt answers with the name of a [FileOutcome].
  Future<FileOutcome> _ask(String method, String name, String contentType, Uint8List bytes) async {
    try {
      final outcome = await platformChannel.invokeMethod<String>(method, {
        'name': name,
        'type': contentType,
        'bytes': bytes,
      });
      return FileOutcome.values.asNameMap()[outcome] ?? FileOutcome.failed;
    } on PlatformException {
      return FileOutcome.failed;
    }
  }
}
