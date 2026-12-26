// Android's side of link_opener.dart.
import 'package:flutter/services.dart';

import 'channel.dart';

Future<bool> openInBrowser(Uri address) async {
  try {
    final opened = await platformChannel.invokeMethod<bool>('openLink', {'address': address.toString()});
    return opened ?? false;
  } on PlatformException {
    return false;
  }
}
