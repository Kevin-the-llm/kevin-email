// The phone's installed CA certificates, from Android (ServerCa.kt), and the
// switch that lets the app trust them.
import '../data/server_cas.dart';
import 'channel.dart';

/// The switch and, while it is on, the phone's CAs.
Future<ServerCas> readPhoneCas() async {
  final answer = await platformChannel.invokeMapMethod<Object?, Object?>('serverCas');
  return ServerCas.fromMap(answer);
}

/// Turns the switch on or off, and reads the result back.
Future<ServerCas> setPhoneCas(bool on) async {
  final answer = await platformChannel.invokeMapMethod<Object?, Object?>('usePhoneCas', {'on': on});
  return ServerCas.fromMap(answer);
}
