# Kevin Email app

Flutter, for Android and the web, from one codebase.

- `lib/data/`: the API client, models, the encrypted cache, login,
  the live connection. `MailApi` is the seam the screens use.
- `lib/platform/`: the server connection, post-quantum TLS on Android
  (`PQ-TLS.md`), the background connection.
- `lib/ui/`: every screen. The app runs on `FakeMailApi`'s sample mail
  until the real client is wired into `lib/main.dart`.

    tool/install_flutter.sh          # prints the Flutter 3.50 folder for PATH
    flutter pub get && flutter test
