// Android's side of file_picker.dart.
import 'package:flutter/services.dart';

import 'channel.dart';
import 'file_picker.dart';
import 'shared_items.dart';

Future<List<PickedFile>> pickFiles() async {
  try {
    final files = await platformChannel.invokeListMethod<Map<Object?, Object?>>('pickFiles');
    return [for (final file in files ?? const <Map<Object?, Object?>>[]) _pickedFile(SharedFile.fromAndroid(file))];
  } on PlatformException {
    return const [];
  }
}

/// Android reads a picked file the same way as a shared one.
PickedFile _pickedFile(SharedFile file) => PickedFile(
  name: file.name,
  size: file.size,
  read: (maxBytes) => const AndroidSharedItems().read(file, maxBytes: maxBytes),
);
