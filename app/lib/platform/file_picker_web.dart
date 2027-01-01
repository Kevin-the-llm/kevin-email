// The browser's side of file_picker.dart.
import 'dart:async';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

import 'file_picker.dart';

Future<List<PickedFile>> pickFiles() {
  final picked = Completer<List<PickedFile>>();
  final input = web.HTMLInputElement()
    ..type = 'file'
    ..multiple = true;
  input.onchange = ((web.Event _) => picked.complete(_filesIn(input))).toJS;
  input.oncancel = ((web.Event _) => picked.complete(const [])).toJS;
  input.click();
  return picked.future;
}

List<PickedFile> _filesIn(web.HTMLInputElement input) {
  final files = input.files!;
  return [for (var index = 0; index < files.length; index++) _pickedFile(files.item(index)!)];
}

PickedFile _pickedFile(web.File file) => PickedFile(
  name: file.name,
  size: file.size,
  read: (maxBytes) => _read(file, maxBytes),
);

Future<Uint8List?> _read(web.File file, int maxBytes) async {
  if (file.size > maxBytes) return null;
  final buffer = await file.arrayBuffer().toDart;
  return buffer.toDart.asUint8List();
}
