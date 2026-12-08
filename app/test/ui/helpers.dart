import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/ui/app.dart';
import 'package:kevinmail/ui/widgets.dart';

const phone = Size(390, 844);
const desktop = Size(1440, 900);

/// Pumps the whole app on a fake at a given screen size.
Future<FakeMailApi> pumpApp(WidgetTester tester, {Size size = phone, FakeMailApi? api, bool signedIn = true}) async {
  mailNow = () => DateTime.utc(2026, 12, 5, 17);
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final fake = api ?? FakeMailApi();
  await tester.pumpWidget(MailApp(api: fake, signedIn: signedIn));
  await tester.pumpAndSettle();
  return fake;
}

/// The words of every Text and RichText on screen, for "contains" checks.
String screenText(WidgetTester tester) =>
    tester.widgetList<RichText>(find.byType(RichText)).map((r) => r.text.toPlainText()).join('\n');

/// The main vertical list on screen (not the horizontal chip rows).
Finder listScroller() => find.descendant(of: find.byType(ListView).last, matching: find.byType(Scrollable)).first;
