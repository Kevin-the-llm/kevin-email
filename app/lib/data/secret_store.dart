// Small secrets (Kevin's renewal key, the server address) and sealed files
// (the mail cache). On Android both are sealed with a key in the Keystore
// that can't leave the phone (lib/platform/vault.dart, Vault.kt). On the web
// and in tests they live in memory only and go when the tab closes.
import 'dart:typed_data';

abstract class SecretStore {
  Future<String?> read(String key);

  /// null removes it.
  Future<void> write(String key, String? value);
}

abstract class SealedBox {
  Future<Uint8List?> get(String name);

  /// null removes it.
  Future<void> put(String name, Uint8List? bytes);

  /// Remove every file (sign-out).
  Future<void> clear();
}

class MemorySecretStore implements SecretStore {
  final Map<String, String> values = {};
  @override
  Future<String?> read(String key) async => values[key];
  @override
  Future<void> write(String key, String? value) async =>
      value == null ? values.remove(key) : values[key] = value;
}

class MemorySealedBox implements SealedBox {
  final Map<String, Uint8List> files = {};
  @override
  Future<Uint8List?> get(String name) async => files[name];
  @override
  Future<void> put(String name, Uint8List? bytes) async =>
      bytes == null ? files.remove(name) : files[name] = bytes;
  @override
  Future<void> clear() async => files.clear();
}
