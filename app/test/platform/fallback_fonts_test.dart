// The web build's fallback fonts (tool/fallback_fonts.sha256) must be the
// ones this Flutter's engine asks for, or some letters show as boxes. After a
// Flutter upgrade this fails with the new list: fetch it with
// tool/fetch_fallback_fonts.sh's base URL and write new sums.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test("the font list matches the engine's", () {
    final root = Platform.environment['FLUTTER_ROOT'];
    final data = File('$root/engine/src/flutter/lib/web_ui/lib/src/engine/font_fallback_data.dart');
    final roboto = File('$root/engine/src/flutter/lib/web_ui/lib/src/engine/canvaskit/fonts.dart');
    if (root == null || !data.existsSync() || !roboto.existsSync()) {
      markTestSkipped("this Flutter has no engine source");
      return;
    }
    final path = RegExp(r"'([a-z0-9]+/v\d+/[^']+\.(?:ttf|woff2|otf))'");
    final want = {
      ...path.allMatches(data.readAsStringSync()).map((m) => m[1]!),
      ...RegExp(r'\}(roboto/v\d+/[^\x27]+\.woff2)')
          .allMatches(roboto.readAsStringSync())
          .map((m) => m[1]!),
    };
    final have = File('tool/fallback_fonts.sha256')
        .readAsLinesSync()
        .where((l) => l.trim().isNotEmpty)
        .map((l) => l.split(RegExp(r'\s+')).last)
        .toSet();
    expect(have.difference(want), isEmpty, reason: 'fonts the engine no longer asks for');
    expect(want.difference(have), isEmpty, reason: 'fonts the engine asks for that are not in the list');
  });
}
