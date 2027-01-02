// The real MailApi: HTTPS to the mail service, with Kevin's login, as
// shared/api/openapi.yaml says.
//
//  * Every call carries "Authorization: Bearer <token>". A 401 renews the
//    token once and repeats the call; a second 401 is SignInAgain.
//  * A POST is repeated only after that 401: the server did not act on it.
//  * 503 login_check_down is MailRefused with the server's words; any other
//    503 from a Kevin call is KevinBusy. 501 is NotBuiltYet; 400, 413, 422
//    and 502 are MailRefused with the server's words (written to show).
//    Any other error is MailError; its words are not shown.
//  * The first page of each view and each opened thread are kept in the
//    sealed cache. When home can't be reached they come from there, and
//    [offline] says so.
import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';

import 'home_http.dart';
import 'login.dart';
import 'mail_api.dart';
import 'mail_cache.dart';
import 'models.dart';
import 'sse.dart';

/// A refusal that is not one of the named ones. Not for the person's eyes.
class MailError implements Exception {
  const MailError(this.status);
  final int status;
  @override
  String toString() => 'MailError($status)';
}

const _viewNames = {
  MailView.forYou: 'for_you',
  MailView.inbox: 'inbox',
  MailView.archived: 'archived',
  MailView.all: 'all',
  MailView.unread: 'unread',
  MailView.starred: 'starred',
  MailView.snoozed: 'snoozed',
  MailView.sent: 'sent',
  MailView.drafts: 'drafts',
  MailView.kevinSpam: 'kevin_spam',
  MailView.trash: 'trash',
};

String _date(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

class HttpMailApi implements MailApi {
  HttpMailApi({
    required this.base,
    required this.http,
    required this.login,
    this.cache,
  });

  /// "https://mail.example.com" (no slash at the end).
  final String base;
  final HomeHttp http;
  final Login login;
  final MailCache? cache;

  /// True while what the screens see came from the cache.
  final offline = ValueNotifier<bool>(false);

  /// The live connection's state, for Settings and debug reports.
  final live = LiveStats();

  /// Calls made and how they ended, for debug reports. No paths with ids.
  final counts = <String, int>{};

  void _count(String what) => counts[what] = (counts[what] ?? 0) + 1;

  Uri _url(String path, [Map<String, String?> query = const {}]) {
    final q = {
      for (final e in query.entries)
        if (e.value != null) e.key: e.value!,
    };
    return Uri.parse('$base$path').replace(queryParameters: q.isEmpty ? null : q);
  }

  static String _id(String id) => Uri.encodeComponent(id);

  /// One call. Gives the response body, or throws.
  Future<String> _call(
    String method,
    String path, {
    Map<String, String?> query = const {},
    Object? body,
    Uint8List? file,
    Map<String, String> headers = const {},
    bool kevin = false,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final url = _url(path, query);
    final text = body == null ? null : jsonEncode(body);
    Future<HomeResponse> once(String token) => http.send(method, url,
        headers: {
          'Accept': 'application/json',
          'Authorization': 'Bearer $token',
          ...headers,
        },
        body: text,
        file: file,
        timeout: timeout);

    HomeResponse res;
    try {
      var token = await login.token();
      res = await once(token);
      if (res.status == 401) {
        login.tokenRefused(token);
        token = await login.renew();
        res = await once(token);
      }
    } on NotHome {
      _count('not_home');
      rethrow;
    }
    _count('${res.status ~/ 100}xx');
    final s = res.status;
    if (s >= 200 && s < 300) {
      offline.value = false;
      return res.body;
    }
    throw _problem(s, res.body, kevin: kevin);
  }

  /// What an answer that is not a 2xx means, from its status and body.
  static Exception _problem(int status, String body, {bool kevin = false}) {
    if (status == 401) return const SignInAgain();
    if (status == 503) return _busyProblem(body, kevin: kevin);
    if (status == 501) return const NotBuiltYet();
    if (status == 422 || status == 502 || status == 400 || status == 403 || status == 413) {
      return MailRefused(_errorWords(body) ?? 'That did not work.');
    }
    return MailError(status);
  }

  static const _loginCheckWords =
      "Can't check your login right now. Try again in a minute.";

  /// What a 503 means, from the body's code. login_check_down is never a
  /// sign-out: the login is kept and the person tries again. On a Kevin
  /// call, kevin_busy, no code or an unknown code all mean Kevin is busy.
  static Exception _busyProblem(String body, {required bool kevin}) {
    final code = _errorField(body, 'code');
    if (code == 'login_check_down') {
      return MailRefused(_errorWords(body) ?? _loginCheckWords);
    }
    if (kevin) return const KevinBusy();
    return const MailError(503);
  }

  static String? _errorWords(String body) => _errorField(body, 'error');

  /// One string field of the API's Error JSON, or null.
  static String? _errorField(String body, String field) {
    try {
      final json = jsonDecode(body);
      if (json is Map && json[field] is String) return json[field] as String;
    } catch (_) {}
    return null;
  }

  static Map<String, dynamic> _obj(String body) =>
      jsonDecode(body) as Map<String, dynamic>;

  // ----- Mail -----

  @override
  Future<ThreadPage> threads(MailView view, {String? account, String? cursor}) async {
    final name = _viewNames[view]!;
    try {
      final body = await _call('GET', '/v1/threads',
          query: {'view': name, 'account': account, 'cursor': cursor});
      if (cursor == null) await cache?.putPage(name, body, account: account);
      return ThreadPage.fromJson(_obj(body));
    } on NotHome {
      final kept = cursor == null ? await cache?.page(name, account: account) : null;
      if (kept == null) rethrow;
      offline.value = true;
      // No next page while away: it would need home.
      final page = ThreadPage.fromJson(_obj(kept));
      return ThreadPage(threads: page.threads);
    } on MailRefused {
      // A server from before this view doesn't know its name.
      if (view == MailView.trash || view == MailView.snoozed) {
        throw const NotBuiltYet();
      }
      rethrow;
    }
  }

  @override
  Future<Map<String, List<String>>> labels() async {
    final labelsByAccount = <String, List<String>>{};
    for (final account in (await me()).accounts) {
      if (account.kind != ProviderKind.gmail) continue;
      final body = _obj(await _call('GET', '/v1/accounts/${_id(account.id)}/folders'));
      labelsByAccount[account.id] = _labelNames(body['folders'] as List);
    }
    return labelsByAccount;
  }

  /// Gmail lists some folders of its own, such as Important, beside the labels.
  static List<String> _labelNames(List<dynamic> folders) {
    final names = <String>[];
    for (final folder in folders.cast<Map<String, dynamic>>()) {
      final name = folder['id'] as String;
      final isGmails = name.startsWith('[Gmail]') || name.startsWith('[Google Mail]');
      if (folder['role'] == 'label' && !isGmails) names.add(name);
    }
    names.sort((a, b) => a.toLowerCase().compareTo(b.toLowerCase()));
    return names;
  }

  @override
  Future<ThreadPage> labelled(MailLabel label, {String? cursor}) async => ThreadPage.fromJson(
        _obj(
          await _call('GET', '/v1/threads', query: {
            'view': 'folder',
            'folder': label.name,
            'account': label.accountId,
            'cursor': cursor,
          }),
        ),
      );

  @override
  Future<Uint8List?> senderLogo(String threadId) async {
    // A notification waits for this, so a slow answer means no logo.
    try {
      final body = await _call('GET', '/v1/threads/${_id(threadId)}/sender-logo',
          timeout: const Duration(seconds: 5));
      final png = _obj(body)['png'];
      if (png is! String) return null;
      return base64Decode(png);
    } catch (_) {
      _count('logo_failed');
      return null;
    }
  }

  /// The kept first page of [view], with no call home. For showing the
  /// inbox at once, before [threads] answers.
  Future<ThreadPage?> keptThreads(MailView view, {String? account}) async {
    final kept = await cache?.page(_viewNames[view]!, account: account);
    return kept == null ? null : ThreadPage(threads: ThreadPage.fromJson(_obj(kept)).threads);
  }

  @override
  Future<Thread> thread(String threadId, {bool trash = false}) async {
    if (trash) {
      return Thread.fromJson(_obj(await _call('GET', '/v1/threads/${_id(threadId)}', query: {'trash': 'true'})));
    }
    try {
      final body = await _call('GET', '/v1/threads/${_id(threadId)}');
      await cache?.putThread(threadId, body);
      return Thread.fromJson(_obj(body));
    } on NotHome {
      final kept = await cache?.thread(threadId);
      if (kept == null) rethrow;
      offline.value = true;
      return Thread.fromJson(_obj(kept));
    } on MailError catch (e) {
      if (e.status == 404) await cache?.dropThread(threadId);
      rethrow;
    }
  }

  @override
  Future<String> threadOfMessage(String messageId) async {
    try {
      return _obj(await _call('GET', '/v1/messages/${_id(messageId)}/thread'))['thread_id'] as String;
    } on MailError catch (e) {
      if (e.status == 404) throw const MailRefused("That email isn't here any more.");
      rethrow;
    }
  }

  @override
  Future<EmailTask> makeTask(String threadId, {bool again = false}) async =>
      EmailTask.fromJson(_obj(await _call('POST', '/v1/threads/${_id(threadId)}/task', body: {'again': again})));

  @override
  Future<void> deleteTask(String taskId) async {
    await _call('DELETE', '/v1/tasks/${_id(taskId)}');
  }

  @override
  Future<ThreadSummary> act(String threadId, String action,
      {String? label, DateTime? until}) async {
    final time = until?.toUtc().toIso8601String();
    try {
      return ThreadSummary.fromJson(_obj(await _call(
          'POST', '/v1/threads/${_id(threadId)}/actions',
          body: {'action': action, 'label': ?label, 'until': ?time})));
    } on MailRefused catch (refusal) {
      // A server from before snoozing doesn't know the action.
      if (action == 'snooze' && refusal.message.startsWith('action ')) {
        throw const MailRefused(
            'Your home server needs an update before it can snooze.');
      }
      rethrow;
    }
  }

  @override
  Future<KevinMark> verdict(String messageId, String verdict) async =>
      KevinMark.fromJson(_obj(await _call(
          'POST', '/v1/messages/${_id(messageId)}/verdict',
          body: {'verdict': verdict})));

  @override
  Future<MailImage> messageImage(String messageId, int index) async =>
      MailImage.fromJson(_obj(await _call('GET', '/v1/messages/${_id(messageId)}/images/$index')));

  @override
  Future<Uint8List> attachment(String messageId, String attachmentId) async {
    final url = _url('/v1/messages/${_id(messageId)}/attachments/${_id(attachmentId)}');
    Future<HomeStream> ask(String token) => http.stream(url, headers: {'Authorization': 'Bearer $token'});

    var token = await login.token();
    var answer = await ask(token);
    if (answer.status == 401) {
      await answer.cancel();
      login.tokenRefused(token);
      token = await login.renew();
      answer = await ask(token);
    }
    _count('${answer.status ~/ 100}xx');
    if (answer.status == 200) return _allBytes(answer);
    if (answer.status == 404) {
      await answer.cancel();
      throw const MailRefused('This file is no longer there.');
    }
    final errorBody = utf8.decode(await _allBytes(answer), allowMalformed: true);
    throw _problem(answer.status, errorBody);
  }

  @override
  Future<Invitation?> invitation(String messageId) async {
    final found = _obj(await _call('GET', '/v1/messages/${_id(messageId)}/invitation'))['invitation'];
    return found == null ? null : Invitation.fromJson(found as Map<String, dynamic>);
  }

  @override
  Future<void> answerInvitation(String messageId, String answer, {String note = ''}) async {
    await _callThatSends('/v1/messages/${_id(messageId)}/invitation/answer',
        {'answer': answer, if (note.isNotEmpty) 'note': note});
  }

  /// Reads [answer] to its end. A big file may take long, so only a silence
  /// ends it.
  static Future<Uint8List> _allBytes(HomeStream answer) async {
    final bytes = BytesBuilder(copy: false);
    try {
      await for (final part in answer.body.timeout(const Duration(seconds: 30))) {
        bytes.add(part);
      }
    } on TimeoutException {
      await answer.cancel();
      throw const NotHome();
    }
    return bytes.takeBytes();
  }

  @override
  Future<void> setSenderImages(String messageId, {required bool always}) async {
    await _call('PUT', '/v1/messages/${_id(messageId)}/sender-images', body: {'always': always});
  }

  @override
  Future<List<BlockedSender>> blockedSenders() async {
    final answer = await _newerCall('GET', '/v1/blocked-senders');
    final senders = (answer['senders'] as List).cast<Map<String, dynamic>>();
    return senders.map(BlockedSender.fromJson).toList();
  }

  @override
  Future<void> setBlocked(String email, {required bool isBlocked}) async {
    try {
      await _call('PUT', '/v1/blocked-senders', body: {'email': email, 'blocked': isBlocked});
    } on MailError catch (e) {
      if (e.status != 404) rethrow;
      throw const MailRefused('Your home server needs an update before it can block senders.');
    }
  }

  @override
  Future<SubscriptionList> subscriptions() async =>
      SubscriptionList.fromJson(await _newerCall('GET', '/v1/subscriptions'));

  @override
  Future<String?> unsubscribe(String accountId, String email) async {
    final answer = await _newerCall(
      'POST',
      '/v1/subscriptions/unsubscribe',
      body: {'account_id': accountId, 'email': email},
    );
    return answer['website'] as String?;
  }

  /// A call that an older server answers with 404.
  Future<Map<String, dynamic>> _newerCall(String method, String path, {Object? body}) async {
    try {
      return _obj(await _call(method, path, body: body));
    } on MailError catch (e) {
      if (e.status == 404) throw const NotBuiltYet();
      rethrow;
    }
  }

  // ----- Kevin (made at home; a slow GPU can take a while) -----

  static const _kevinWait = Duration(seconds: 120);

  @override
  Future<KevinSummary> summarize(String threadId) async =>
      KevinSummary.fromJson(_obj(await _call('POST', '/v1/kevin/summary',
          body: {'thread_id': threadId}, kevin: true, timeout: _kevinWait)));

  @override
  Future<BookingList> bookings(String threadId) async =>
      BookingList.fromJson(_obj(await _call('GET', '/v1/threads/${_id(threadId)}/bookings',
          kevin: true, timeout: _kevinWait)));

  @override
  Future<List<String>> suggestReplies(String threadId) async {
    final j = _obj(await _call('POST', '/v1/kevin/replies',
        body: {'thread_id': threadId}, kevin: true, timeout: _kevinWait));
    return ((j['replies'] as List?) ?? const []).cast<String>();
  }

  @override
  Future<String> write(String instruction,
      {String? prompt, String? draft, String? threadId}) async {
    final j = _obj(await _call('POST', '/v1/kevin/write',
        body: {
          'instruction': instruction,
          'prompt': ?prompt,
          'draft': ?draft,
          'thread_id': ?threadId,
        },
        kevin: true,
        timeout: _kevinWait));
    return j['text'] as String;
  }

  @override
  Future<List<Map<String, dynamic>>> proofread(String text) async {
    final j = _obj(await _call('POST', '/v1/kevin/proofread',
        body: {'text': text}, kevin: true, timeout: _kevinWait));
    return ((j['fixes'] as List?) ?? const []).cast<Map<String, dynamic>>();
  }

  @override
  Future<DebugReport> sendDebugReport({
    required String reason,
    required String appVersion,
    required String platform,
    String? note,
    required List<String> lines,
  }) async {
    final body = {
      'reason': reason,
      'app_version': appVersion,
      'platform': platform,
      'note': ?note,
      'lines': lines,
    };
    try {
      final j = _obj(await _call('POST', '/v1/debug-reports', body: body, kevin: true, timeout: _kevinWait));
      return DebugReport.fromJson(j);
    } on MailError catch (e) {
      // A server from before 0.7.0 has no such call.
      if (e.status == 404) {
        throw const MailRefused('Your home server is too old for debug logs. Update Kevin Email there first.');
      }
      rethrow;
    }
  }

  @override
  Future<AskAnswer> ask(String question, {String? account}) async =>
      AskAnswer.fromJson(_obj(await _call('POST', '/v1/kevin/ask',
          body: {'question': question, 'account': ?account},
          kevin: true,
          timeout: _kevinWait)));

  @override
  Future<Briefing?> briefing() async {
    try {
      return Briefing.fromJson(_obj(await _call('GET', '/v1/briefing')));
    } on MailError catch (e) {
      if (e.status == 404) return null;
      rethrow;
    }
  }

  @override
  Future<List<Nudge>> nudges() async {
    try {
      final answer = _obj(await _call('GET', '/v1/nudges'));
      return [for (final nudge in answer['nudges'] as List) Nudge.fromJson(nudge as Map<String, dynamic>)];
    } on MailError catch (e) {
      // A server from before nudges.
      if (e.status == 404) return const [];
      rethrow;
    }
  }

  @override
  Future<void> dismissNudge(String messageId) => _call('DELETE', '/v1/nudges/${_id(messageId)}');

  // ----- Settings and the person -----

  @override
  Future<Settings> settings() async =>
      Settings.fromJson(_obj(await _call('GET', '/v1/settings')));

  @override
  Future<Settings> saveSettings(Settings settings) async => Settings.fromJson(
      _obj(await _call('PUT', '/v1/settings', body: settings.toJson())));

  @override
  Future<Connection> connection() async =>
      Connection.fromJson(_obj(await _call('GET', '/v1/connection')));

  @override
  Future<KevinMemory> kevinMemory() async =>
      KevinMemory.fromJson(_obj(await _call('GET', '/v1/kevin/memory', kevin: true)));

  @override
  Future<KevinMemory> changeKevinMemory({required bool isOn}) async =>
      KevinMemory.fromJson(_obj(await _call('PUT', '/v1/kevin/memory', body: {'on': isOn}, kevin: true)));

  @override
  Future<List<Address>> contacts() async => [
        for (final contact in _obj(await _call('GET', '/v1/contacts'))['contacts'] as List)
          Address.fromJson(contact as Map<String, dynamic>),
      ];

  @override
  Future<Me> me() async => Me.fromJson(_obj(await _call('GET', '/v1/me')));

  @override
  Future<Account> addAccount(AccountCreate account) async => Account.fromJson(
      _obj(await _call('POST', '/v1/accounts', body: account.toJson(), timeout: const Duration(seconds: 60))));

  @override
  Future<String?> googleClientId() async {
    try {
      return _obj(await _call('GET', '/v1/google/sign-in'))['client_id'] as String?;
    } on MailError catch (e) {
      // A server from before Google's sign-in.
      if (e.status == 404) return null;
      rethrow;
    }
  }

  @override
  Future<Account> addGoogleAccount(String code, {String? displayName}) async {
    final body = {'code': code, 'display_name': ?displayName};
    final answer = await _call('POST', '/v1/google/sign-in', body: body, timeout: const Duration(seconds: 60));
    return Account.fromJson(_obj(answer));
  }

  @override
  Future<bool?> sharesGoogleContacts() async {
    try {
      return _obj(await _call('GET', '/v1/google/contacts'))['shared'] as bool;
    } on MailError catch (e) {
      if (e.status == 404) return null;
      rethrow;
    }
  }

  @override
  Future<void> removeAccount(String accountId) async {
    await _call('DELETE', '/v1/accounts/${_id(accountId)}');
  }

  @override
  Future<Account> saveSender(String accountId, {required String name, required String signature}) async {
    final sender = {'sender_name': name, 'signature': signature};
    return Account.fromJson(_obj(await _call('PUT', '/v1/accounts/${_id(accountId)}/sender', body: sender)));
  }

  // ----- Writing -----

  @override
  Future<String> upload(String filename, Uint8List bytes) async {
    final body = await _call('POST', '/v1/uploads',
        query: {'filename': filename},
        file: bytes,
        // 25 MB over a phone's slow connection to home.
        timeout: const Duration(minutes: 5));
    return _obj(body)['id'] as String;
  }

  @override
  Future<Draft> saveDraft(Outgoing outgoing, {String? draftId}) async =>
      Draft.fromJson(_obj(await (draftId == null
          ? _call('POST', '/v1/drafts', body: outgoing.toJson())
          : _call('PUT', '/v1/drafts/${_id(draftId)}', body: outgoing.toJson()))));

  @override
  Future<void> deleteDraft(String draftId) async {
    await _call('DELETE', '/v1/drafts/${_id(draftId)}');
  }

  /// What the person sees when a send got no answer: it may have gone.
  static const maybeSent =
      'No clear answer while sending. It may have gone: look in Sent before '
      'you send it again.';

  @override
  Future<String> send(Outgoing outgoing) async {
    final body = await _callThatSends('/v1/send', outgoing.toJson());
    return _obj(body)['message_id'] as String;
  }

  @override
  Future<OutboxMail?> sendSoon(Outgoing outgoing) async {
    final waiting = await _addToOutbox({'outgoing': outgoing.toJson()});
    if (waiting == null) await send(outgoing);
    return waiting;
  }

  @override
  Future<OutboxMail> sendLater(Outgoing outgoing, DateTime time) async {
    final waiting = await _addToOutbox({
      'outgoing': outgoing.toJson(),
      'send_at': time.toUtc().toIso8601String(),
    });
    if (waiting == null) {
      throw const MailRefused('Your home server needs an update before it can send later.');
    }
    return waiting;
  }

  /// Null from a server from before the outbox. Nothing was sent then.
  Future<OutboxMail?> _addToOutbox(Map<String, dynamic> body) async {
    final headers = {'Idempotency-Key': _randomKey()};
    Future<String> add() =>
        _call('POST', '/v1/outbox', body: body, headers: headers, timeout: const Duration(seconds: 90));
    try {
      try {
        return OutboxMail.fromJson(_obj(await add()));
      } on NoAnswer {
        // Home may have it already. The same key keeps it from sending two.
        return OutboxMail.fromJson(_obj(await add()));
      }
    } on NoAnswer {
      throw const MailRefused(maybeSent);
    } on MailError catch (problem) {
      if (problem.status != 404) rethrow;
      return null;
    }
  }

  /// Text that no other message of this person has.
  static String _randomKey() {
    final random = Random.secure();
    return List.generate(24, (_) => random.nextInt(36).toRadixString(36)).join();
  }

  @override
  Future<List<OutboxMail>> outbox() async {
    try {
      final answer = _obj(await _call('GET', '/v1/outbox'));
      return [for (final mail in answer['mail'] as List) OutboxMail.fromJson(mail as Map<String, dynamic>)];
    } on MailError catch (problem) {
      // A server from before the outbox.
      if (problem.status == 404) return const [];
      rethrow;
    }
  }

  @override
  Future<TakenBack> takeBack(String outboxId) async {
    final answer = _obj(await _changeOutbox('DELETE', outboxId));
    return TakenBack(draftId: answer['draft_id'] as String, threadId: answer['thread_id'] as String);
  }

  @override
  Future<void> sendNow(String outboxId) => _changeOutbox('PUT', outboxId, body: const <String, dynamic>{});

  @override
  Future<OutboxMail> reschedule(String outboxId, DateTime time) async => OutboxMail.fromJson(
        _obj(await _changeOutbox('PUT', outboxId, body: {'send_at': time.toUtc().toIso8601String()})),
      );

  Future<String> _changeOutbox(String method, String outboxId, {Map<String, dynamic>? body}) async {
    try {
      return await _call(method, '/v1/outbox/${_id(outboxId)}', body: body);
    } on MailError catch (problem) {
      if (problem.status == 409) throw const MailRefused('It is too late: it was sent already.');
      rethrow;
    }
  }

  /// A call that sends a mail, so a second try could send it twice.
  Future<String> _callThatSends(String path, Map<String, dynamic> body) async {
    try {
      return await _call('POST', path, body: body, timeout: const Duration(seconds: 90));
    } on NoAnswer {
      // Not "can't reach home": the mail may be out, and a second tap would
      // send it twice.
      throw const MailRefused(maybeSent);
    } on MailError catch (problem) {
      // Home lost the mail server's answer, so home does not know either.
      if (problem.status == 409) throw const MailRefused(maybeSent);
      rethrow;
    }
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
  }) async =>
      SearchPage.fromJson(_obj(await _call('GET', '/v1/search', query: {
        'q': q,
        'account': account,
        'from': from,
        'after': after == null ? null : _date(after),
        'before': before == null ? null : _date(before),
        'has_attachment': hasAttachment?.toString(),
        'label': label,
        'cursor': cursor,
      })));

  // ----- The live connection -----

  Stream<MailEvent>? _events;

  /// One connection however many listen; it closes when the last one goes.
  @override
  Stream<MailEvent> events() => _events ??= liveEvents(
        stats: live,
        renew: () async {
          await login.renew();
        },
        open: (lastId) async {
          final token = await login.token();
          final s = await http.stream(_url('/v1/events'), headers: {
            'Accept': 'text/event-stream',
            'Cache-Control': 'no-cache',
            'Authorization': 'Bearer $token',
            'Last-Event-ID': ?lastId,
          });
          if (s.status == 401) login.tokenRefused(token);
          return (s.status, utf8Chunks(s.body), s.cancel);
        },
      )
          .map((e) {
            try {
              return MailEvent.fromJson(jsonDecode(e.data) as Map<String, dynamic>);
            } catch (_) {
              return null;
            }
          })
          .where((e) => e != null)
          .cast<MailEvent>()
          .asBroadcastStream(onCancel: (sub) {
            sub.cancel();
            _events = null;
          });
}
