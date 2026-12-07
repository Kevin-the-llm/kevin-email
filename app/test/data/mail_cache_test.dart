import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/mail_cache.dart';
import 'package:kevinmail/data/secret_store.dart';

void main() {
  test('keeps the newest threads only', () async {
    final box = MemorySealedBox();
    final cache = MailCache(box, maxThreads: 3);
    for (final id in ['a', 'b', 'c', 'd']) {
      await cache.putThread(id, '{"id":"$id"}');
    }
    await cache.putThread('b', '{"id":"b2"}'); // b is newest again
    await cache.putThread('e', '{"id":"e"}');
    expect(await cache.thread('a'), isNull);
    expect(await cache.thread('c'), isNull);
    expect(await cache.thread('b'), '{"id":"b2"}');
    expect(await cache.threadCount(), 3);
    // A fresh cache over the same box reads the same order.
    expect(await MailCache(box, maxThreads: 3).threadCount(), 3);
  });

  test('pages by view and account; names are safe file names', () async {
    final box = MemorySealedBox();
    final cache = MailCache(box);
    await cache.putPage('for_you', '1');
    await cache.putPage('for_you', '2', account: 'a/../../x');
    await cache.putThread('../../etc', '3');
    expect(await cache.page('for_you'), '1');
    expect(await cache.page('for_you', account: 'a/../../x'), '2');
    for (final name in box.files.keys) {
      expect(name, matches(RegExp(r'^[A-Za-z0-9._-]+$')));
    }
    await cache.clear();
    expect(box.files, isEmpty);
    expect(await cache.page('for_you'), isNull);
  });
}
