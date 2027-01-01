// The files attached to an email being written. They go home while the person
// writes, so Send is quick.
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import 'look.dart';

/// Gmail's limit for all the files of one email. The server has the same one.
const maxAttachedBytes = 25 * 1024 * 1024;

/// A file to attach, before it is read.
class FileToAttach {
  const FileToAttach({required this.name, this.size, required this.read});
  final String name;

  /// Null when it is not known until the file is read.
  final int? size;

  /// The bytes, or null when there are more than [maxAttachedBytes].
  final Future<Uint8List?> Function() read;
}

enum UploadState { waiting, attached, failed, tooBig }

/// One file of an email, and how far it is on its way home.
class OutgoingFile {
  OutgoingFile(this._source) : size = _source.size;
  final FileToAttach _source;
  int? size;
  UploadState state = UploadState.waiting;
  String? _uploadId;

  String get name => _source.name;
}

class OutgoingFiles extends ChangeNotifier {
  OutgoingFiles(this._api, List<FileToAttach> sources) : all = [for (final source in sources) OutgoingFile(source)];

  final MailApi _api;
  final List<OutgoingFile> all;
  Future<void>? _uploading;
  bool _isDisposed = false;

  bool get isUploading => all.any((file) => file.state == UploadState.waiting);

  Iterable<OutgoingFile> get _attached => all.where((file) => file.state == UploadState.attached);

  List<OutgoingFile> get notAttached => all.where((file) => file.state != UploadState.attached).toList();

  /// For Outgoing.uploads.
  List<String> get uploadIds => [for (final file in _attached) file._uploadId!];

  /// Sends the waiting files home. One at a time, so that a few big ones don't
  /// fill the phone's memory. Ends when none waits any more.
  Future<void> upload() => _uploading ??= _uploadWaiting().whenComplete(() => _uploading = null);

  Future<void> _uploadWaiting() async {
    while (isUploading && !_isDisposed) {
      await _uploadOne(all.firstWhere((file) => file.state == UploadState.waiting));
    }
  }

  Future<void> _uploadOne(OutgoingFile file) async {
    try {
      file.state = await _read(file);
    } on SignInAgain {
      file.state = UploadState.failed;
      rethrow;
    } catch (_) {
      // The other app took the file back, or home can't be reached. The row
      // offers another try.
      file.state = UploadState.failed;
    } finally {
      if (!_isDisposed) notifyListeners();
    }
  }

  Future<UploadState> _read(OutgoingFile file) async {
    final bytes = await file._source.read();
    if (bytes == null) return UploadState.tooBig;
    file.size = bytes.length;
    final othersSize = _attached.fold(0, (sum, other) => sum + other.size!);
    if (othersSize + bytes.length > maxAttachedBytes) return UploadState.tooBig;
    file._uploadId = await _api.upload(file.name, bytes);
    return UploadState.attached;
  }

  /// Makes [file] wait for the next [upload].
  void retry(OutgoingFile file) {
    file.state = UploadState.waiting;
    notifyListeners();
  }

  /// Adds [sources], which wait for the next [upload].
  void add(Iterable<FileToAttach> sources) {
    all.addAll(sources.map(OutgoingFile.new));
    notifyListeners();
  }

  void removeAll() {
    all.clear();
    notifyListeners();
  }

  void remove(OutgoingFile file) {
    all.remove(file);
    notifyListeners();
  }

  @override
  void dispose() {
    _isDisposed = true;
    super.dispose();
  }
}

class OutgoingFileRow extends StatelessWidget {
  const OutgoingFileRow({super.key, required this.file, required this.onRetry, required this.onRemove});
  final OutgoingFile file;
  final VoidCallback onRetry, onRemove;

  /// Why [file] is not attached, or null when nothing is wrong.
  String? get _problem => switch (file.state) {
    UploadState.waiting || UploadState.attached => null,
    UploadState.failed => "This file couldn't be attached.",
    UploadState.tooBig => 'Too big: an email can carry 25 MB in all.',
  };

  @override
  Widget build(BuildContext context) {
    final colors = context.mail;
    final problem = _problem;
    final size = file.size;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 4, 0),
      child: Row(
        children: [
          Icon(Icons.description_outlined, size: 20, color: colors.soft),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  file.name,
                  style: TextStyle(fontWeight: FontWeight.w700, color: colors.ink),
                ),
                if (problem != null) Text(problem, style: TextStyle(fontSize: 12, color: colors.dangerInk)),
              ],
            ),
          ),
          if (size != null)
            Text('${(size / 1024).ceil()} KB', style: TextStyle(fontSize: 12, color: colors.soft)),
          if (file.state == UploadState.waiting)
            Padding(
              padding: const EdgeInsets.only(left: 12),
              child: SizedBox.square(
                dimension: 16,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: colors.accent,
                  semanticsLabel: 'Attaching ${file.name}',
                ),
              ),
            ),
          if (file.state == UploadState.failed)
            IconButton(
              tooltip: 'Try ${file.name} again',
              onPressed: onRetry,
              icon: const Icon(Icons.refresh),
            ),
          IconButton(
            tooltip: 'Remove ${file.name}',
            onPressed: onRemove,
            icon: const Icon(Icons.close),
          ),
        ],
      ),
    );
  }
}
