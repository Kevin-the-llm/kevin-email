// What other apps on the phone share into a new email (SharedItem.kt).
import 'package:flutter/services.dart';

import 'background.dart';
import 'channel.dart';

/// A file another app shared. Only its name is known until it is read.
class SharedFile {
  const SharedFile({required this.uri, required this.name, this.size});

  /// As SharedFiles.kt describes it.
  SharedFile.fromAndroid(Map<Object?, Object?> file)
    : uri = file['uri'] as String,
      name = file['name'] as String,
      size = file['size'] as int?;

  final String uri, name;

  /// Null when the other app doesn't say.
  final int? size;
}

class SharedItem {
  const SharedItem({
    this.subject = '',
    this.text = '',
    this.to = const [],
    this.cc = const [],
    this.files = const [],
  });
  final String subject, text;
  final List<String> to, cc;
  final List<SharedFile> files;
}

abstract class SharedItems {
  /// Something was shared: [take] has it.
  Stream<void> get arrived;

  /// The shared item that waits, once. Null when there is none.
  Future<SharedItem?> take();

  /// The bytes of [file], or null when it has more than [maxBytes].
  Future<Uint8List?> read(SharedFile file, {required int maxBytes});

  /// Goes back to the app that shared, and shows [words] there.
  Future<void> finish(String words);
}

/// Android's share sheet. The web app is in no share sheet, so nothing comes.
class AndroidSharedItems implements SharedItems {
  const AndroidSharedItems();

  @override
  Stream<void> get arrived => Background.instance.shareArrived;

  @override
  Future<SharedItem?> take() async {
    if (!onAndroid) return null;
    try {
      final item = await platformChannel.invokeMapMethod<String, Object?>('takeShare');
      return item == null ? null : _itemFrom(item);
    } on PlatformException {
      return null;
    } on MissingPluginException {
      return null;
    }
  }

  static SharedItem _itemFrom(Map<String, Object?> item) => SharedItem(
    subject: item['subject'] as String,
    text: item['text'] as String,
    to: (item['to'] as List).cast<String>(),
    cc: (item['cc'] as List).cast<String>(),
    files: [for (final file in item['files'] as List) SharedFile.fromAndroid(file as Map)],
  );

  @override
  Future<Uint8List?> read(SharedFile file, {required int maxBytes}) =>
      platformChannel.invokeMethod<Uint8List>('readShared', {'uri': file.uri, 'maxBytes': maxBytes});

  @override
  Future<void> finish(String words) => platformChannel.invokeMethod<void>('finishShare', {'words': words});
}

/// This build's way. Tests put another one here.
SharedItems sharedItems = const AndroidSharedItems();
