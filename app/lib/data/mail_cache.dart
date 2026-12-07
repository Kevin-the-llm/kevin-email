// The local copy of what the person last saw, so the inbox opens at once
// and mail can still be read when home can't be reached.
//
// It keeps the API's own JSON: the first page of each view and the newest
// [maxThreads] threads that were opened. Every file is sealed (AES-256-GCM
// with a Keystore key on Android, lib/platform/vault.dart); on the web it is
// memory only. Sign-out wipes it.
//
// Only first pages are kept: older pages, search and Kevin's answers always
// come from home.
import 'dart:convert';
import 'dart:typed_data';

import 'secret_store.dart';

class MailCache {
  MailCache(this.box, {this.maxThreads = 200});
  final SealedBox box;
  final int maxThreads;

  static const _index = 'threads.index';

  /// Newest last. Loaded on first use.
  List<String>? _order;

  static String _safe(String id) =>
      base64Url.encode(utf8.encode(id)).replaceAll('=', '');

  String _pageName(String view, String? account) =>
      'page.${_safe('$view|${account ?? ''}')}';
  String _threadName(String id) => 'thread.${_safe(id)}';

  Future<String?> _read(String name) async {
    final b = await box.get(name);
    if (b == null) return null;
    try {
      return utf8.decode(b);
    } on FormatException {
      return null;
    }
  }

  Future<void> _write(String name, String? text) =>
      box.put(name, text == null ? null : Uint8List.fromList(utf8.encode(text)));

  Future<String?> page(String view, {String? account}) =>
      _read(_pageName(view, account));

  Future<void> putPage(String view, String json, {String? account}) =>
      _write(_pageName(view, account), json);

  Future<String?> thread(String id) => _read(_threadName(id));

  Future<void> putThread(String id, String json) async {
    final order = await _loadOrder();
    order
      ..remove(id)
      ..add(id);
    while (order.length > maxThreads) {
      await _write(_threadName(order.removeAt(0)), null);
    }
    await _write(_threadName(id), json);
    await _write(_index, jsonEncode(order));
  }

  Future<void> dropThread(String id) async {
    final order = await _loadOrder();
    if (order.remove(id)) await _write(_index, jsonEncode(order));
    await _write(_threadName(id), null);
  }

  Future<List<String>> _loadOrder() async {
    if (_order != null) return _order!;
    try {
      final raw = await _read(_index);
      _order = raw == null ? [] : (jsonDecode(raw) as List).cast<String>();
    } catch (_) {
      _order = [];
    }
    return _order!;
  }

  /// How many threads are kept, for debug reports.
  Future<int> threadCount() async => (await _loadOrder()).length;

  Future<void> clear() async {
    _order = [];
    await box.clear();
  }
}
