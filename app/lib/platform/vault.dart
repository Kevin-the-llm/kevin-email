// Android's side of SecretStore and SealedBox: Vault.kt seals everything
// with AES-256-GCM under a key made in the Android Keystore. The key can't
// leave the phone, so a copy of the files is of no use anywhere else, and
// the files are left out of every backup (data_extraction_rules.xml).
import 'dart:typed_data';

import '../data/secret_store.dart';
import 'channel.dart';

class VaultSecretStore implements SecretStore {
  const VaultSecretStore();

  @override
  Future<String?> read(String key) =>
      platformChannel.invokeMethod<String>('secretRead', {'key': key});

  @override
  Future<void> write(String key, String? value) =>
      platformChannel.invokeMethod<void>('secretWrite', {'key': key, 'value': value});
}

class VaultSealedBox implements SealedBox {
  const VaultSealedBox();

  @override
  Future<Uint8List?> get(String name) =>
      platformChannel.invokeMethod<Uint8List>('boxGet', {'name': name});

  @override
  Future<void> put(String name, Uint8List? bytes) =>
      platformChannel.invokeMethod<void>('boxPut', {'name': name, 'bytes': bytes});

  @override
  Future<void> clear() => platformChannel.invokeMethod<void>('boxClear');
}
