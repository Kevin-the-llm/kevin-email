# Post-quantum TLS from the app

**Result: it depends on the Flutter version. CI, the release build and the
web image all use Flutter 3.50.2 (`app/tool/install_flutter.sh`), so the
app is post-quantum.**

- **Flutter 3.50 (Dart 3.14) and newer:** Dart's own TLS (BoringSSL, built
  into the Flutter engine) offers the hybrid post-quantum key exchange
  X25519MLKEM768 first. The app's calls to the mail service and to Kevin
  use it whenever the server accepts it, with no Conscrypt and no Android
  networking bridge.
- **Flutter 3.44 (Dart 3.12), the Flutter inside the CI image:** classic
  X25519 only. Builds made with it are
  NOT post-quantum, so the image's Flutter is not used.

Routing calls through Conscrypt is not needed.

## How it was checked

A small server read the TLS ClientHello that the app's own `HttpClient`
sends (with the app's setup: `SecurityContext(withTrustedRoots: false)` and
only one bundled CA) and listed the groups in it:

| Client | supported_groups (in order) | key_share sent |
|---|---|---|
| Dart 3.14.2 VM, Flutter 3.50.2 engine (`flutter test`) | X25519MLKEM768, x25519, secp256r1, secp384r1 | X25519MLKEM768, x25519 |
| Dart 3.12.0 VM, Flutter 3.44.0 engine (`flutter test`) | x25519, secp256r1, secp384r1 | x25519 |

The Android engine (`flutter.jar`, `libflutter.so`) ships the same BoringSSL
as the host engine of the same Flutter version.

With 3.50 the key share for X25519MLKEM768 is sent in the first flight, so a
server that prefers it (the ingress does: `ssl_ecdh_curve
X25519MLKEM768:X25519`) completes in one round trip, with no
HelloRetryRequest.

## Still to see on a phone

On a real phone (or an emulator), open Settings and look at the "Secure"
row: it shows `/v1/connection`, which is the group the ingress actually
negotiated (`X-SSL-Curve`). With a 3.50 build it should say X25519MLKEM768.

## The web build

The browser does TLS. Current Chrome, Edge and Firefox offer X25519MLKEM768
by default, whatever Flutter version built the page.
