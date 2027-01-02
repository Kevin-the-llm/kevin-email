// Lists that are longer than one page of the server's answer.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/fake_mail_api.dart';
import 'package:kevinmail/data/mail_api.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/spam.dart';
import 'package:kevinmail/ui/widgets.dart';

import 'helpers.dart';

const _pageSize = 50;

/// 120 mails in every view and every search, 50 to a page, as home answers.
class _LongLists extends FakeMailApi {
  bool nextPageFails = false;

  /// While this is set, the next pages wait for it.
  Completer<void>? nextPageWaits;
  final _mails = [for (var number = 1; number <= 120; number++) _mail(number)];

  static ThreadSummary _mail(int number) => ThreadSummary(
    id: 't$number',
    accountId: 'a_gmail',
    subject: 'Mail number $number.',
    participants: const [FakeMailApi.dana],
    snippet: '',
    lastDate: DateTime.utc(2026, 12, 5).subtract(Duration(hours: number)),
    unread: false,
    starred: false,
    messageCount: 1,
    labels: const ['INBOX'],
    kevin: const KevinMark(verdict: Verdict.ok),
  );

  (List<ThreadSummary>, String?) _page(String? cursor) {
    if (cursor != null && nextPageFails) throw Exception('timeout');
    final start = int.parse(cursor ?? '0');
    final end = start + _pageSize;
    if (end >= _mails.length) return (_mails.sublist(start), null);
    return (_mails.sublist(start, end), '$end');
  }

  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async {
    final (threads, next) = _page(cursor);
    return ThreadPage(threads: threads, nextCursor: next);
  }

  @override
  Future<ThreadSummary> act(String threadId, String action, {String? label, DateTime? until}) async {
    final mail = _mails.firstWhere((mail) => mail.id == threadId);
    _mails.remove(mail);
    return mail;
  }

  @override
  Future<SearchPage> search(
    String q, {
    String? account,
    String? from,
    DateTime? after,
    DateTime? before,
    bool? hasAttachment,
    String? label,
    String? cursor,
  }) async {
    if (cursor != null) await nextPageWaits?.future;
    final (threads, next) = _page(cursor);
    final hits = [
      for (final thread in threads)
        SearchHit(
          ref: MessageRef(
            messageId: 'm_${thread.id}',
            threadId: thread.id,
            subject: thread.subject,
            from: FakeMailApi.dana,
            date: thread.lastDate,
          ),
          snippet: '',
        ),
    ];
    return SearchPage(hits: hits, nextCursor: next);
  }
}

Future<void> _openInbox(WidgetTester tester, _LongLists api) async {
  await pumpApp(tester, api: api);
  await tester.tap(find.text('Inbox'));
  await tester.pumpAndSettle();
}

Future<void> _scrollTo(WidgetTester tester, String words) =>
    tester.scrollUntilVisible(find.text(words), 600, scrollable: listScroller(), maxScrolls: 100);

void main() {
  testWidgets('the Inbox goes on after the first page, and stays long when mail comes in', (tester) async {
    final api = _LongLists();
    await _openInbox(tester, api);
    await _scrollTo(tester, 'Mail number 120.');

    api.emit(MailEvent(id: '1', type: 'thread.updated', at: DateTime.utc(2026), threadId: 't1'));
    await tester.pumpAndSettle();
    expect(find.text('Mail number 120.'), findsOneWidget);
  });

  testWidgets('a next page that fails offers Load more', (tester) async {
    final api = _LongLists()..nextPageFails = true;
    await _openInbox(tester, api);
    await _scrollTo(tester, 'Load more');
    api.nextPageFails = false;
    await tester.ensureVisible(find.text('Load more'));
    // The "Can't reach home" message covers the button for a moment.
    await tester.pumpAndSettle(const Duration(seconds: 5));
    await tester.tap(find.text('Load more'));
    await tester.pumpAndSettle();
    await _scrollTo(tester, 'Mail number 51.');
  });

  testWidgets('Kevin/Spam goes on after the first page', (tester) async {
    await pumpApp(tester, api: _LongLists());
    tester.state<NavigatorState>(find.byType(Navigator)).push(
      MaterialPageRoute<void>(builder: (_) => SpamScreen(api: _LongLists())),
    );
    await tester.pumpAndSettle();
    await _scrollTo(tester, 'Mail number 120.');
    await _scrollTo(tester, "120 messages. Gmail's own spam folder is separate.");
  });

  testWidgets('search results go on after the first page', (tester) async {
    await pumpApp(tester, api: _LongLists());
    await tester.tap(find.text('Search or ask your inbox'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'mail');
    await tester.pumpAndSettle(const Duration(seconds: 1));
    await _scrollTo(tester, 'Mail number 120.');
  });

  testWidgets('deleting far down in Kevin/Spam keeps the place in the list', (tester) async {
    await pumpApp(tester, api: _LongLists());
    tester.state<NavigatorState>(find.byType(Navigator)).push(
      MaterialPageRoute<void>(builder: (_) => SpamScreen(api: _LongLists())),
    );
    await tester.pumpAndSettle();
    await _scrollTo(tester, 'Mail number 119.');
    await tester.tap(find.text('Delete').last);
    await tester.pumpAndSettle();
    expect(find.textContaining('Deleted "Mail number'), findsOneWidget);
    expect(find.text('Mail number 116.'), findsOneWidget);
  });

  testWidgets('the same search again, while its next page loads, still goes on', (tester) async {
    final api = _LongLists()..nextPageWaits = Completer<void>();
    await pumpApp(tester, api: api);
    await tester.tap(find.text('Search or ask your inbox'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'mail');
    await tester.pumpAndSettle(const Duration(seconds: 1));
    // The spinner of the row that loads the next page never settles.
    for (var drag = 0; drag < 12; drag++) {
      await tester.drag(listScroller(), const Offset(0, -600));
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byType(LoadMoreRow), findsOneWidget);
    await tester.testTextInput.receiveAction(TextInputAction.search);
    await tester.pump(const Duration(milliseconds: 100));
    api.nextPageWaits!.complete();
    await tester.pumpAndSettle();
    await _scrollTo(tester, 'Mail number 120.');
  });
}
