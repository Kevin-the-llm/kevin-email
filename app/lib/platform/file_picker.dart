// Picking files to attach: with Android's own screen (FilePicker.kt), or the
// browser's in the web build.
import 'dart:typed_data';

import 'file_picker_android.dart' if (dart.library.js_interop) 'file_picker_web.dart' as impl;

/// A file the person picked. Its bytes are not read yet.
class PickedFile {
  const PickedFile({required this.name, this.size, required this.read});
  final String name;

  /// Null when it is not known until the file is read.
  final int? size;

  /// The bytes, or null when there are more than [maxBytes].
  final Future<Uint8List?> Function(int maxBytes) read;
}

/// Empty when the person went back. Tests put a fake here.
Future<List<PickedFile>> Function() pickFiles = impl.pickFiles;
