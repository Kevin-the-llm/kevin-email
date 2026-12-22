// Who the person's own mail goes to, in Sent and Drafts.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/models.dart';

import 'helpers.dart';

void main() {
  testWidgets('Sent and Drafts show who the mail goes to', (tester) async {
    final api = FakeMailApi();
    Outgoing mail(List<Address> to) => Outgoing(accountId: 'a_gmail', to: to, subject: 'Trip', bodyText: 'Hi');
    await api.send(mail(const [FakeMailApi.dana, FakeMailApi.sam]));
    await api.saveDraft(mail(const []));
    await pumpApp(tester, api: api);
    for (final (view, row) in [('Sent', 'To: Dana Whitfield, Sam Okafor'), ('Drafts', 'No recipient yet')]) {
      await tester.tap(find.byTooltip('Open menu'));
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(ListTile, view));
      await tester.pumpAndSettle();
      expect(find.text(row), findsOneWidget);
    }
  });
}
