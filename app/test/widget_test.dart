import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/main.dart';

void main() {
  testWidgets('starts on the inbox', (tester) async {
    await tester.pumpWidget(KevinMailApp(api: FakeMailApi()));
    await tester.pumpAndSettle();
    expect(find.text('For you'), findsWidgets);
  });
}
