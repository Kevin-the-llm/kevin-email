// Compose, with Help me write. Kevin only ever writes into the draft; the
// person's own tap on Send is the only thing that sends.
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import '../platform/file_picker.dart';
import 'attachments.dart';
import 'formatted_text.dart';
import 'later.dart';
import 'look.dart';
import 'outgoing_files.dart';
import 'recipient_row.dart';
import 'report.dart';
import 'widgets.dart';

/// The ways to answer a message.
enum AnswerKind { reply, replyAll, forward }

/// What a new draft starts with.
class ComposeSeed {
  const ComposeSeed({
    this.accountId,
    this.to = const [],
    this.cc = const [],
    this.bcc = const [],
    this.subject = '',
    this.body = '',
    this.formats = const [],
    this.inReplyTo,
    this.forwardOf,
    this.quotedText = '',
    this.quoteOf,
    this.attachments = const [],
    this.threadId,
    this.draftId,
    this.greet = false,
    this.files = const [],
    this.isShared = false,
  });

  final String? accountId, inReplyTo, threadId;

  /// The message whose [attachments] the server adds when this is sent.
  final String? forwardOf;
  final List<Attachment> attachments;

  /// The message answered or forwarded, under its heading. Kept apart from
  /// [body] so Kevin's writing help never changes what someone else wrote.
  final String quotedText;

  /// The message whose layout the server puts under this. Null when there is
  /// only [quotedText], as in a draft from an older server.
  final String? quoteOf;

  /// The styled parts of [body].
  final List<TextFormat> formats;

  /// The saved draft this goes on with. Saving replaces it, sending removes it.
  final String? draftId;
  final List<Address> to, cc, bcc;
  final String subject, body;

  /// Wrap [body] in "Hi Dana," and the sender's name, as a reply would.
  final bool greet;

  /// Files to attach, which home does not have yet.
  final List<FileToAttach> files;

  /// Another app shared this, so closing keeps it in Drafts even when the
  /// person typed nothing.
  final bool isShared;

  bool get isReply => inReplyTo != null;

  bool get isForward => quotedText.startsWith(_forwardedMarker);

  /// Answers [message], which is part of [thread], in the way [kind] says.
  factory ComposeSeed.answer(Thread thread, Message message, AnswerKind kind, {String body = ''}) {
    if (kind == AnswerKind.forward) return ComposeSeed._forward(thread, message);
    return ComposeSeed._reply(thread, message, everyone: kind == AnswerKind.replyAll, body: body);
  }

  /// The person's own addresses are dropped once their accounts load.
  factory ComposeSeed._reply(Thread thread, Message message, {required bool everyone, required String body}) {
    // Following up on their own mail goes to the people it was sent to.
    final to = [if (!_isSent(message)) message.from];
    if (everyone || to.isEmpty) to.addAll(message.to);
    final seen = <String>{};
    bool isNew(Address address) => seen.add(address.email.toLowerCase());
    return ComposeSeed(
      accountId: thread.accountId,
      to: to.where(isNew).toList(),
      cc: everyone ? message.cc.where(isNew).toList() : const [],
      subject: _hasPrefix(thread.subject, const ['re:']) ? thread.subject : 'Re: ${thread.subject}',
      body: body,
      inReplyTo: message.id,
      threadId: thread.id,
      greet: true,
      quotedText: _answeredText(message),
      quoteOf: message.id,
    );
  }

  factory ComposeSeed._forward(Thread thread, Message message) => ComposeSeed(
    accountId: thread.accountId,
    subject: _hasPrefix(message.subject, const ['fwd:', 'fw:']) ? message.subject : 'Fwd: ${message.subject}',
    forwardOf: message.id,
    quotedText: _forwardedText(message),
    quoteOf: message.id,
    attachments: message.attachments,
    threadId: thread.id,
  );

  static bool _hasPrefix(String subject, List<String> prefixes) => prefixes.any(subject.toLowerCase().startsWith);

  static const _forwardedMarker = '---------- Forwarded message ---------';

  /// The original under the headers Gmail puts above a forwarded message.
  static String _forwardedText(Message message) {
    final lines = [
      _forwardedMarker,
      'From: ${_nameAndEmail(message.from)}',
      'Date: ${fullDate(message.date)}',
      'Subject: ${message.subject}',
      'To: ${message.to.map(_nameAndEmail).join(', ')}',
      if (message.cc.isNotEmpty) 'Cc: ${message.cc.map(_nameAndEmail).join(', ')}',
      '',
      _bodyToQuote(message),
    ];
    return lines.join('\n');
  }

  /// The original as Gmail puts it under a reply.
  static String _answeredText(Message message) {
    final heading = 'On ${fullDate(message.date)} ${_nameAndEmail(message.from)} wrote:';
    final quotedLines = _bodyToQuote(message).split('\n').map((line) => '> $line');
    return '$heading\n\n${quotedLines.join('\n')}';
  }

  /// The server takes a million characters. The layout is never cut.
  static const _mostQuotedCharacters = 400000;

  static String _bodyToQuote(Message message) => message.bodyText.length <= _mostQuotedCharacters
      ? message.bodyText
      : message.bodyText.substring(0, _mostQuotedCharacters);

  static String _nameAndEmail(Address address) =>
      address.name.isEmpty ? address.email : '${address.name} <${address.email}>';

  /// Goes on with the draft in [t], the one called [id] if it says so. Null
  /// when there is none.
  static ComposeSeed? draft(Thread t, {String? id}) {
    final draft = t.messages.where((m) => _isDraft(m) && (id == null || m.id == id)).lastOrNull;
    if (draft == null) return null;
    // A draft that was saved again leaves its old copy in Trash.
    final answered = t.messages.where((m) => !_isDraft(m) && !_isTrash(m)).lastOrNull;
    final words = draft.draft ?? _plainDraft(draft.bodyText);
    return ComposeSeed(
      accountId: draft.accountId,
      to: draft.to,
      cc: draft.cc,
      bcc: draft.bcc,
      subject: draft.subject,
      body: words.bodyText,
      formats: words.formats,
      quotedText: words.quotedText,
      quoteOf: draft.draft == null || words.quotedText.isEmpty ? null : draft.id,
      // Each save makes a new message, so the files come from the last one.
      forwardOf: draft.attachments.isEmpty ? null : draft.id,
      attachments: draft.attachments,
      inReplyTo: answered?.id,
      threadId: answered == null ? null : t.id,
      draftId: draft.id,
    );
  }

  /// A draft that is plain text. One from an older version of the app can have
  /// a forwarded message in it.
  static DraftText _plainDraft(String text) {
    final bodyEnd = _forwardedStart(text) ?? text.length;
    return DraftText(bodyText: _withoutGap(text, bodyEnd), quotedText: text.substring(bodyEnd));
  }

  /// Where the forwarded message starts. Null when there is none, also when
  /// the marker is inside a quoted ("> ") line of a reply.
  static int? _forwardedStart(String text) {
    if (text.startsWith(_forwardedMarker)) return 0;
    final newlineBefore = text.indexOf('\n$_forwardedMarker');
    return newlineBefore < 0 ? null : newlineBefore + 1;
  }

  /// The person's words, without the empty line between them and the forward.
  static String _withoutGap(String text, int end) => end == text.length ? text : text.substring(0, end).trimRight();

  static bool _isSent(Message m) => m.labels.any((label) => label.toLowerCase() == 'sent');

  static bool _isTrash(Message m) => m.labels.any((label) => label.toLowerCase() == 'trash');

  /// The server's label is "drafts"; Gmail's own word is "DRAFT".
  /// An old version of a draft is in Trash.
  static bool _isDraft(Message m) =>
      !_isTrash(m) && m.labels.any((label) => const {'drafts', 'draft'}.contains(label.toLowerCase()));
}

/// Takes a message back before it goes out, and gives what Compose goes on with.
Future<ComposeSeed> takeBack(MailApi api, String outboxId) async {
  final taken = await api.takeBack(outboxId);
  final seed = ComposeSeed.draft(await api.thread(taken.threadId), id: taken.draftId);
  if (seed == null) throw const MailRefused('It was not sent. Look for it in Drafts.');
  return seed;
}

class ComposeScreen extends StatefulWidget {
  const ComposeScreen({super.key, required this.api, this.seed = const ComposeSeed()});
  final MailApi api;
  final ComposeSeed seed;

  @override
  State<ComposeScreen> createState() => _ComposeScreenState();
}

class _ComposeScreenState extends State<ComposeScreen> {
  // Kept in State so a rebuild never throws away what was typed.
  final key = GlobalKey<ComposeEditorState>();

  bool _closing = false;

  MailApi get api => widget.api;
  ComposeSeed get seed => widget.seed;

  /// Saves the draft and closes, once, however often Close is tapped.
  Future<void> _close() async {
    if (_closing) return;
    _closing = true;
    final mayClose = await key.currentState?.saveIfDirty() ?? true;
    _closing = false;
    if (mayClose) _leave();
  }

  /// Closes this screen if it is still open. A second pop would close the
  /// Inbox too, and leave a black screen. Gives what became of the email to
  /// whoever opened this.
  void _leave() {
    if (!mounted || ModalRoute.of(context)?.isCurrent != true) return;
    Navigator.of(context).pop(key.currentState?.ending ?? '');
  }

  /// By then this screen is closed, so the next one opens from [navigator].
  ValueChanged<ComposeSeed> _reopenWith(NavigatorState navigator) => (seed) {
    if (!navigator.mounted) return;
    navigator.push(
      MaterialPageRoute<void>(
        builder: (_) => ComposeScreen(api: api, seed: seed),
      ),
    );
  };

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _close();
      },
      child: Scaffold(
        body: SafeArea(
          child: ComposeEditor(
            key: key,
            api: api,
            seed: seed,
            onClose: () => Navigator.of(context).maybePop(),
            onSent: _leave,
            onReopen: _reopenWith(Navigator.of(context)),
          ),
        ),
      ),
    );
  }
}

class ComposeEditor extends StatefulWidget {
  const ComposeEditor({
    super.key,
    required this.api,
    required this.seed,
    required this.onReopen,
    this.compact = false,
    this.onClose,
    this.onSent,
  });

  final MailApi api;
  final ComposeSeed seed;

  /// Opens Compose again with an email that was taken back after Send.
  final ValueChanged<ComposeSeed> onReopen;

  /// The web layout's inline reply box.
  final bool compact;
  final VoidCallback? onClose;

  /// The message was sent, or its draft deleted: nothing is left to write.
  final VoidCallback? onSent;

  @override
  State<ComposeEditor> createState() => ComposeEditorState();
}

class ComposeEditorState extends State<ComposeEditor> {
  final _body = FormattedTextController();
  final _bodyFocus = FocusNode();
  final _subject = TextEditingController();
  final _prompt = TextEditingController();
  late final _to = RecipientField('To', widget.seed.to);
  late final _cc = RecipientField('Cc', widget.seed.cc);
  late final _bcc = RecipientField('Bcc', widget.seed.bcc);
  late final _recipientFields = [_to, _cc, _bcc];

  /// The person asked for the Cc and Bcc rows.
  bool _isCcOpen = false;

  /// The inline box shows its recipients as rows, to change them.
  bool _isEditingRecipients = false;
  Set<String> _myEmails = const {};
  List<Account> _accounts = const [];
  String _myName = '';
  String? _accountId, _draftId, _forwardOf, _quoteOf;

  /// The signature at the end of the text. The person may have changed it since.
  String _signature = '';

  /// What goes out under the person's own words. Empty once they removed it.
  late String _quotedText = widget.seed.quotedText;
  bool _isQuoteShown = false;
  List<Fix>? _fixes;
  bool _kevinWorking = false, _sending = false, _deleting = false, _helpOpen = false, _dirty = false;

  late final OutgoingFiles _files;

  /// What became of the email, in words for the person. Empty when it was
  /// neither sent nor saved.
  String ending = '';

  /// What Kevin last wrote into the draft, for a report.
  String? _kevinWrote;

  @override
  void initState() {
    super.initState();
    _forwardOf = widget.seed.forwardOf;
    _quoteOf = widget.seed.quoteOf;
    _accountId = widget.seed.accountId;
    _draftId = widget.seed.draftId;
    _subject.text = widget.seed.subject;
    _body.write(widget.seed.body, widget.seed.formats);
    for (final c in [_body, _subject, for (final field in _recipientFields) field.input]) {
      c.addListener(() => _dirty = true);
    }
    _dirty = widget.seed.isShared;
    _files = OutgoingFiles(widget.api, widget.seed.files)..addListener(_onFilesChange);
    _helpOpen = !widget.compact;
    _loadMe();
    _uploadFiles();
  }

  /// On the web the box stays open when a newer message comes, and answers that one.
  @override
  void didUpdateWidget(ComposeEditor oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.seed.quoteOf == oldWidget.seed.quoteOf) return;
    _quoteOf = widget.seed.quoteOf;
    _quotedText = widget.seed.quotedText;
  }

  @override
  void dispose() {
    for (final c in [_body, _subject, _prompt, for (final field in _recipientFields) field.input]) {
      c.dispose();
    }
    _files.dispose();
    _bodyFocus.dispose();
    super.dispose();
  }

  void _onFilesChange() => setState(() {});

  /// Sends the files home. Each row shows how its own file is doing.
  Future<void> _uploadFiles() => guarded(context, _files.upload);

  /// Lets the person pick files and attaches them.
  Future<void> _attachFiles() async {
    final picked = await pickFiles();
    if (!mounted || picked.isEmpty) return;
    _dirty = true;
    _files.add(picked.map(_fileToAttach));
    await _uploadFiles();
  }

  static FileToAttach _fileToAttach(PickedFile file) =>
      FileToAttach(name: file.name, size: file.size, read: () => file.read(maxAttachedBytes));

  void _retryFile(OutgoingFile file) {
    _files.retry(file);
    _uploadFiles();
  }

  void _removeFile(OutgoingFile file) {
    _dirty = true;
    _files.remove(file);
  }

  Future<void> _loadMe() async {
    final me = await guarded(context, () => widget.api.me());
    if (me == null || !mounted) return;
    setState(() {
      _accounts = me.accounts;
      _myEmails = me.accounts.map((a) => a.email.toLowerCase()).toSet();
      _myName = me.name;
      _accountId ??= me.accounts.firstOrNull?.id;
      // A draft keeps the recipients it was saved with, the person included.
      if (widget.seed.draftId == null) _dropMe();
      // Typing that started before me() came back is kept and still counts as a change.
      final wasDirty = _dirty;
      if (!_dirty && widget.seed.greet && widget.seed.body.isNotEmpty) _body.write(_greeted(widget.seed.body));
      // A saved draft has its signature already.
      if (widget.seed.draftId == null) _useSignatureOf(_account);
      _dirty = wasDirty;
    });
  }

  Account? get _account => _accounts.where((account) => account.id == _accountId).firstOrNull;

  /// An older server sends plain text only.
  bool get _canFormat => _account?.signature != null;

  /// What stands between the person's words and their signature.
  String get _signatureEnd => _signature.isEmpty ? '' : '\n\n$_signature';

  /// How much of the text comes before the signature.
  int get _wordsEnd => _body.text.length - (_body.text.endsWith(_signatureEnd) ? _signatureEnd.length : 0);

  /// What the person wrote, without their signature.
  String get _words => _body.text.substring(0, _wordsEnd);

  /// Puts the account's signature at the end, in place of the last one. What is
  /// typed stays, and so does the cursor.
  void _useSignatureOf(Account? account) {
    _body.replace(_wordsEnd, _body.text.length, '');
    _signature = account?.signature ?? '';
    final cursor = _words.isEmpty ? const TextSelection.collapsed(offset: 0) : _body.selection;
    _body.replace(_body.text.length, _body.text.length, _signatureEnd);
    _body.selection = cursor;
  }

  /// Puts [words] in place of the person's own, above their signature.
  void _replaceWords(String words) {
    _body.write(words + _signatureEnd);
    _body.selection = TextSelection.collapsed(offset: words.length);
  }

  void _changeAccount(String? accountId) => setState(() {
    _accountId = accountId;
    if (widget.seed.draftId == null) _useSignatureOf(_account);
  });

  /// Takes the person out of the recipients, unless they wrote only to themselves.
  void _dropMe() {
    bool isSomeoneElse(Address address) => !_myEmails.contains(address.email.toLowerCase());
    final others = _to.chosen.where(isSomeoneElse).toList();
    if (others.isNotEmpty) _to.chosen = others;
    _cc.chosen = _cc.chosen.where(isSomeoneElse).toList();
  }

  /// Reply or Reply all chosen in the web layout: the words typed so far stay.
  void setRecipients(ComposeSeed seed) {
    setState(() {
      _to.chosen = seed.to;
      _cc.chosen = seed.cc;
      _dropMe();
      _dirty = true;
    });
  }

  /// For the keyboard's Reply, which goes on with writing.
  void focusBody() => _bodyFocus.requestFocus();

  String _greeted(String text) {
    final first = _to.chosen.firstOrNull?.name.split(' ').first ?? '';
    // A signature says who it is from.
    final name = (_account?.signature ?? '').isEmpty ? _myName : '';
    return '${first.isEmpty ? 'Hi' : 'Hi $first'},\n\n$text\n\n$name'.trimRight();
  }

  /// A suggested reply tapped in the web layout lands here.
  void setBody(String text) {
    setState(() {
      if (text.isNotEmpty) _replaceWords(_greeted(text));
      _fixes = null;
    });
  }

  Outgoing _outgoing() {
    final hasQuote = _quotedText.isNotEmpty;
    final own = hasQuote ? _body.text.trimRight() : _body.text;
    final ownAndGap = hasQuote && own.isNotEmpty ? '$own\n\n' : own;
    return Outgoing(
      accountId: _accountId ?? '',
      to: _to.chosen,
      cc: _cc.chosen,
      bcc: _bcc.chosen,
      subject: _subject.text,
      bodyText: '$ownAndGap$_quotedText',
      formats: _body.formats(length: own.length),
      // The server counts characters, and an emoji is one.
      quote: hasQuote && _quoteOf != null ? Quote(messageId: _quoteOf!, start: ownAndGap.runes.length) : null,
      inReplyTo: widget.seed.inReplyTo,
      forwardOf: _forwardOf,
      uploads: _files.uploadIds,
      draftId: _draftId,
    );
  }

  /// Saves the draft if anything changed. When that fails it asks what to
  /// do. Returns false when the person wants to keep writing.
  Future<bool> saveIfDirty() async {
    if (!mounted) return true;
    _addTyped();
    // A draft that is saved already is saved again, also when it is empty now.
    final empty =
        _draftId == null &&
        _words.trim().isEmpty &&
        _subject.text.trim() == widget.seed.subject.trim() &&
        _files.all.isEmpty;
    if (!_dirty || empty) return true;
    await _waitForFiles();
    if (!mounted) return true;
    Draft? saved;
    var signedOut = false;
    if (_accountId != null) {
      saved = await guarded(context, () async {
        try {
          return await widget.api.saveDraft(_outgoing(), draftId: _draftId);
        } on SignInAgain {
          signedOut = true;
          rethrow;
        }
      });
    }
    // The sign-in screen has taken over: there is nothing left to ask.
    if (!mounted || signedOut) return true;
    if (saved == null) return _askToDiscard();
    _draftId = saved.id;
    // Saving replaced the draft that held the files and the quote.
    if (widget.seed.draftId != null && _forwardOf != null) _forwardOf = saved.id;
    if (widget.seed.draftId != null && _quoteOf != null) _quoteOf = saved.id;
    _dirty = false;
    _end(_savedWords());
    return true;
  }

  /// Keeps and shows what became of the email.
  void _end(String words) {
    ending = words;
    say(context, words);
  }

  String _savedWords() {
    final missing = _files.notAttached;
    if (missing.isEmpty) return 'Saved to Drafts';
    return 'Saved to Drafts without ${missing.map((file) => file.name).join(', ')}';
  }

  /// Waits until every file is home or has failed.
  Future<void> _waitForFiles() async {
    if (!_files.isUploading) return;
    say(context, 'Attaching the files first…');
    await _uploadFiles();
  }

  /// The draft could not be saved: true when the person gives it up.
  Future<bool> _askToDiscard() async {
    final discard = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Draft not saved'),
        content: const Text("Kevin Email can't save this draft right now. If you close it, your words are lost."),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Discard')),
          FilledButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep writing')),
        ],
      ),
    );
    if (discard != true) return false;
    _dirty = false;
    return true;
  }

  /// Everyone the email goes to.
  List<Address> get _everyone => [for (final field in _recipientFields) ...field.chosen];

  /// Turns what is typed under To, Cc and Bcc into recipients. Returns false
  /// when some of it is not an email address.
  bool _addTyped() {
    for (final field in _recipientFields) {
      if (!_addTypedIn(field)) return false;
    }
    return true;
  }

  /// What is not an email address stays in the box, with a message.
  bool _addTypedIn(RecipientField field) {
    if (field.input.text.trim().isEmpty) return true;
    final typed = TypedRecipients.read(field.input.text);
    final wrong = typed.wrong.join(', ');
    setState(() {
      field.chosen = [...field.chosen, ...typed.addresses];
      field.input.text = wrong;
    });
    if (wrong.isEmpty) return true;
    say(context, '"$wrong" is not a full email address.');
    return false;
  }

  /// A contact picked from the suggestions. Recipients typed before it are
  /// still in the box, so they are added too.
  void _addSuggested(RecipientField field, Address contact) {
    setState(() => field.chosen = [...field.chosen, contact]);
    _addTypedIn(field);
  }

  /// Enter in a row. A full address is taken as it is typed: the suggestion
  /// may be someone else whose address starts the same way.
  void _enterRecipient(RecipientField field, VoidCallback chooseHighlighted) {
    final typed = TypedRecipients.read(field.input.text);
    if (typed.wrong.isNotEmpty) chooseHighlighted();
    _addTypedIn(field);
  }

  /// A deleted draft can't come back, so a stray tap must not be enough.
  Future<bool> _askToDelete() async {
    final delete = await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        title: const Text('Delete this draft?'),
        content: const Text("You can't get it back."),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialog, false), child: const Text('Keep it')),
          FilledButton(onPressed: () => Navigator.pop(dialog, true), child: const Text('Delete')),
        ],
      ),
    );
    return delete ?? false;
  }

  Future<void> _deleteDraft() async {
    if (!await _askToDelete() || !mounted) return;
    setState(() => _deleting = true);
    final deleted = await guarded(context, () async {
      await widget.api.deleteDraft(_draftId!);
      return true;
    });
    if (!mounted) return;
    if (deleted == null) {
      setState(() => _deleting = false);
      return;
    }
    _dirty = false;
    _end('Draft deleted');
    widget.onSent?.call();
  }

  /// Whether there is someone to send to and an account to send from. Says what is missing.
  bool _canSend() {
    if (!_addTyped()) return false;
    if (_everyone.isEmpty) {
      say(context, 'Add who it goes to first.');
      return false;
    }
    if (_accountId == null) {
      say(context, 'Add a mail account in Settings first.');
      return false;
    }
    return true;
  }

  Future<void> _sendLater() async {
    if (!_canSend()) return;
    final time = await askWhen(context, title: 'Schedule send', choices: sendChoices(mailNow().toLocal()));
    if (time != null && mounted) await _send(at: time);
  }

  /// Sends it now, or [at] a later time.
  Future<void> _send({DateTime? at}) async {
    if (!_canSend()) return;
    setState(() => _sending = true);
    await _waitForFiles();
    if (!mounted) return;
    final missing = _files.notAttached.firstOrNull;
    if (missing != null) {
      setState(() => _sending = false);
      say(context, '${missing.name} is not attached. Try it again or remove it first.');
      return;
    }
    var isSent = false;
    final waiting = await guarded(context, () async {
      final answer = at == null ? await widget.api.sendSoon(_outgoing()) : await widget.api.sendLater(_outgoing(), at);
      isSent = true;
      return answer;
    });
    if (!mounted) return;
    setState(() => _sending = false);
    if (!isSent) return;
    _dirty = false;
    _endSent(waiting);
    if (widget.onSent != null) {
      widget.onSent!();
    } else {
      _files.removeAll();
      setState(() {
        _replaceWords('');
        _fixes = null;
        _dirty = false;
      });
    }
  }

  /// Says that it goes out, with Undo while home still holds it back.
  void _endSent(OutboxMail? waiting) {
    if (waiting == null || waiting.secondsLeft == 0) {
      _end('Sent');
      return;
    }
    ending = waiting.isScheduled ? 'Goes out ${laterTime(waiting.sendAt)}' : 'Sending…';
    say(
      context,
      ending,
      action: 'Undo',
      onAction: _undoSend(waiting),
      duration: waiting.isScheduled ? actionMessageDuration : Duration(seconds: waiting.secondsLeft),
    );
  }

  /// Takes the email back and opens it again. This editor is closed by then,
  /// so what it needs is looked up now.
  VoidCallback _undoSend(OutboxMail waiting) {
    final api = widget.api;
    final onReopen = widget.onReopen;
    final screen = Navigator.of(context).context;
    return () async {
      final seed = await guarded(screen, () => takeBack(api, waiting.id));
      if (seed != null) onReopen(seed);
    };
  }

  Future<void> _kevin(String instruction) async {
    final before = _words;
    final (textBefore, formatsBefore) = (_body.text, _body.formats());
    if (instruction != 'write' && before.trim().isEmpty) {
      say(context, 'Write something first, then Kevin can help.');
      return;
    }
    setState(() {
      _kevinWorking = true;
      _fixes = null;
    });
    final out = await guarded(
      context,
      () => widget.api.write(
        instruction,
        prompt: instruction == 'write' ? _prompt.text : null,
        draft: before.isEmpty ? null : before,
        threadId: widget.seed.threadId,
      ),
    );
    if (!mounted) return;
    setState(() => _kevinWorking = false);
    if (out == null) return;
    setState(() {
      _replaceWords(out);
      _kevinWrote = out;
    });
    if (instruction == 'write') _prompt.clear();
    say(
      context,
      'Kevin wrote into your draft',
      action: 'Undo',
      onAction: () {
        if (mounted) setState(() => _body.write(textBefore, formatsBefore));
      },
    );
  }

  Future<void> _proofread() async {
    final text = _words;
    if (text.trim().isEmpty) {
      say(context, 'Write something first, then Kevin can proofread it.');
      return;
    }
    setState(() => _kevinWorking = true);
    final raw = await guarded(context, () => widget.api.proofread(text));
    if (!mounted) return;
    setState(() => _kevinWorking = false);
    if (raw == null) return;
    final fixes = usableFixes(text, raw.map(Fix.fromJson));
    if (fixes.isEmpty) {
      say(context, 'Kevin found nothing to fix.');
      return;
    }
    setState(() => _fixes = fixes);
  }

  void _accept(Iterable<Fix> which) {
    final fixes = _fixes ?? const <Fix>[];
    final chosen = which.toSet();
    // Apply from the end so earlier offsets stay right.
    for (final f in fixes.reversed.where(chosen.contains)) {
      _body.replace(f.start, f.end, f.replacement);
    }
    final shift = <Fix>[];
    for (final f in fixes.where((f) => !chosen.contains(f))) {
      final delta = chosen
          .where((c) => c.end <= f.start)
          .fold<int>(0, (s, c) => s + c.replacement.length - (c.end - c.start));
      shift.add(
        Fix(start: f.start + delta, end: f.end + delta, original: f.original, replacement: f.replacement, why: f.why),
      );
    }
    setState(() => _fixes = shift.isEmpty ? null : shift);
  }

  @override
  Widget build(BuildContext context) => CallbackShortcuts(
    bindings: {
      const SingleActivator(LogicalKeyboardKey.enter, control: true): _sendByKey,
      const SingleActivator(LogicalKeyboardKey.enter, meta: true): _sendByKey,
    },
    child: widget.compact ? _compact() : _full(),
  );

  void _sendByKey() {
    if (!_sending) _send();
  }

  String get _title {
    if (widget.seed.draftId != null) return 'Draft';
    if (widget.seed.forwardOf != null) return 'Forward';
    return widget.seed.isReply ? 'Reply' : 'New message';
  }

  Widget _full() {
    final p = context.mail;
    return Column(
      children: [
        SizedBox(
          height: 56,
          child: Row(
            children: [
              IconButton(tooltip: 'Close draft', icon: const Icon(Icons.close), onPressed: widget.onClose),
              Expanded(
                child: Text(
                  _title,
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: p.ink),
                ),
              ),
              if (widget.seed.draftId != null)
                IconButton(
                  tooltip: 'Delete draft',
                  icon: const Icon(Icons.delete_outline),
                  onPressed: _sending || _deleting ? null : _deleteDraft,
                ),
              IconButton(
                tooltip: 'Attach a file',
                icon: const Icon(Icons.attach_file),
                onPressed: _sending ? null : _attachFiles,
              ),
              IconButton(
                tooltip: 'Schedule send',
                icon: const Icon(Icons.schedule_send_outlined),
                onPressed: _sending ? null : _sendLater,
              ),
              Padding(
                padding: const EdgeInsets.only(right: 12),
                child: AccentButton(label: 'Send', icon: Icons.send_rounded, onPressed: _sending ? null : _send),
              ),
            ],
          ),
        ),
        Expanded(
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _headers(),
                Padding(padding: const EdgeInsets.fromLTRB(16, 12, 16, 12), child: _editor(minLines: 8)),
                ..._fileRows(),
                _quoted(),
              ],
            ),
          ),
        ),
        if (_canFormat && _fixes == null)
          Padding(padding: const EdgeInsets.symmetric(horizontal: 8), child: FormatBar(_body)),
        // Proofreading replaces the Help me write panel until it is done.
        if (_fixes != null)
          Padding(padding: const EdgeInsets.fromLTRB(12, 0, 12, 12), child: _fixBar())
        else if (_helpOpen && MediaQuery.viewInsetsOf(context).bottom == 0)
          _helpPanel()
        else if (_helpOpen)
          // Keyboard up: keep only the row of Kevin buttons, so the draft stays visible.
          _kevinRow(),
      ],
    );
  }

  List<Widget> _fileRows() => [
    for (final file in _files.all)
      OutgoingFileRow(file: file, onRetry: () => _retryFile(file), onRemove: () => _removeFile(file)),
  ];

  Widget _compact() {
    final p = context.mail;
    return MailCard(
      margin: EdgeInsets.zero,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (_isEditingRecipients) ..._recipientRows() else _recipientSummary(),
          const SizedBox(height: 6),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: p.bg,
              border: Border.all(color: p.edge),
              borderRadius: BorderRadius.circular(14),
            ),
            child: _editor(minLines: 3),
          ),
          if (_canFormat && _fixes == null) FormatBar(_body),
          ..._quotedAnswer(),
          ..._fileRows(),
          if (_fixes != null) Padding(padding: const EdgeInsets.only(top: 10), child: _fixBar()),
          if (_helpOpen) Padding(padding: const EdgeInsets.only(top: 10), child: _helpPanel(inline: true)),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              SoftButton(
                label: 'Help me write',
                selected: _helpOpen,
                onPressed: () => setState(() => _helpOpen = !_helpOpen),
              ),
              SoftButton(label: 'Proofread', onPressed: _kevinWorking ? null : _proofread),
              SoftButton(label: 'Attach a file', icon: Icons.attach_file, onPressed: _sending ? null : _attachFiles),
              SoftButton(
                label: 'Ask Kevin',
                onPressed: () => say(context, 'Asking Kevin about one thread is coming later.'),
              ),
              SoftButton(
                label: 'Schedule send',
                icon: Icons.schedule_send_outlined,
                onPressed: _sending ? null : _sendLater,
              ),
              AccentButton(label: 'Send', icon: Icons.send_rounded, onPressed: _sending ? null : _send),
            ],
          ),
        ],
      ),
    );
  }

  /// "Reply to Dana and Sam" above the inline box, with a way to change them.
  Widget _recipientSummary() {
    final colors = context.mail;
    return Row(
      children: [
        Expanded(
          child: Text(
            _replyTitle(),
            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: colors.soft),
          ),
        ),
        TextButton(
          onPressed: () => setState(() {
            _isEditingRecipients = true;
            _isCcOpen = true;
          }),
          child: const Text('Cc/Bcc'),
        ),
      ],
    );
  }

  String _replyTitle() {
    final recipients = _everyone;
    if (recipients.isEmpty) return 'Reply';
    if (recipients.length == 1) return 'Reply to ${recipients.single.shown}';
    final names = [for (final person in recipients) person.name.isEmpty ? person.email : person.name.split(' ').first];
    return 'Reply to ${names.join(' and ')}';
  }

  /// The message that goes along and its files, as they will be sent.
  Widget _quoted() {
    final seed = widget.seed;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final attachment in seed.attachments)
            AttachmentRow(api: null, messageId: seed.forwardOf ?? '', attachment: attachment),
          if (seed.isForward) _quotedWords() else ..._quotedAnswer(),
        ],
      ),
    );
  }

  Widget _quotedWords() =>
      SelectableText(_quotedText, style: TextStyle(fontSize: 14, height: 1.5, color: context.mail.soft));

  /// The message answered, folded behind three dots as in Gmail.
  List<Widget> _quotedAnswer() {
    if (_quotedText.isEmpty) return const [];
    return [
      QuoteToggle(isShown: _isQuoteShown, onTap: () => setState(() => _isQuoteShown = !_isQuoteShown)),
      if (_isQuoteShown) ...[
        _quotedWords(),
        TextButton(onPressed: _removeQuote, child: const Text('Remove quoted text')),
      ],
    ];
  }

  void _removeQuote() => setState(() {
    _quotedText = '';
    _dirty = true;
  });

  /// Cc and Bcc show once they are asked for, or hold someone.
  List<Widget> _recipientRows() => [
    _recipientRow(
      _to,
      trailing: _showsCcAndBcc
          ? null
          : TextButton(onPressed: () => setState(() => _isCcOpen = true), child: const Text('Cc/Bcc')),
    ),
    if (_showsCcAndBcc) ...[_recipientRow(_cc), _recipientRow(_bcc)],
  ];

  bool get _showsCcAndBcc => _isCcOpen || !_cc.isEmpty || !_bcc.isEmpty;

  Widget _recipientRow(RecipientField field, {Widget? trailing}) => RecipientRow(
    key: ValueKey(field.label),
    api: widget.api,
    field: field,
    alreadyChosen: _everyone,
    onRemove: (address) => _removeRecipient(field, address),
    onSuggested: (contact) => _addSuggested(field, contact),
    onEnter: (chooseHighlighted) => _enterRecipient(field, chooseHighlighted),
    trailing: trailing,
  );

  void _removeRecipient(RecipientField field, Address address) => setState(() {
    field.chosen = [...field.chosen]..remove(address);
    // The row stays, so that someone else can be added to it.
    if (field != _to) _isCcOpen = true;
    _dirty = true;
  });

  Widget _headers() {
    final p = context.mail;
    final account = _account;
    return Column(
      children: [
        ComposeLine(
          label: 'From',
          child: _accounts.length > 1
              ? DropdownButton<String>(
                  value: _accountId,
                  isExpanded: true,
                  underline: const SizedBox.shrink(),
                  items: [for (final a in _accounts) DropdownMenuItem(value: a.id, child: Text(a.displayName))],
                  onChanged: _changeAccount,
                )
              : Row(
                  children: [
                    Text(
                      account?.displayName ?? '',
                      style: TextStyle(fontWeight: FontWeight.w700, color: p.ink),
                    ),
                    if (account != null) ...[
                      const SizedBox(width: 8),
                      Pill(
                        account.kind == ProviderKind.gmail ? 'IMAP' : account.kind.name.toUpperCase(),
                        kind: PillKind.plain,
                      ),
                    ],
                  ],
                ),
        ),
        ..._recipientRows(),
        ComposeLine(
          label: 'Subject',
          child: TextField(
            controller: _subject,
            style: TextStyle(fontWeight: FontWeight.w700, color: p.ink),
            decoration: const InputDecoration(isCollapsed: true, border: InputBorder.none),
          ),
        ),
      ],
    );
  }

  Widget _editor({required int minLines}) {
    final p = context.mail;
    final fixes = _fixes;
    final style = TextStyle(fontSize: 15.5, height: 1.55, color: p.ink);
    if (fixes == null) {
      return Stack(
        children: [
          FormatShortcuts(
            controller: _body,
            child: TextField(
              controller: _body,
              focusNode: _bodyFocus,
              minLines: minLines,
              maxLines: null,
              readOnly: _kevinWorking,
              style: style,
              decoration: InputDecoration(
                hintText: 'Write your message',
                isCollapsed: true,
                border: InputBorder.none,
                hintStyle: TextStyle(color: p.soft),
              ),
            ),
          ),
          if (_kevinWorking)
            Positioned(
              right: 0,
              top: 0,
              child: Row(
                children: [
                  const KevinOctopus(size: 20),
                  const SizedBox(width: 6),
                  Text(
                    'Kevin is writing…',
                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: p.chipInk),
                  ),
                ],
              ),
            ),
        ],
      );
    }
    // The proofread view: struck-out originals and Kevin's fixes, inline.
    final text = _body.text;
    final spans = <InlineSpan>[];
    var at = 0;
    for (final f in fixes) {
      spans.add(TextSpan(text: text.substring(at, f.start)));
      final accept = TapGestureRecognizer()..onTap = () => _accept([f]);
      spans.add(
        TextSpan(
          text: text.substring(f.start, f.end),
          recognizer: accept,
          semanticsLabel: 'Kevin suggests ${f.replacement} instead of ${f.original}',
          style: TextStyle(backgroundColor: p.dangerTint, color: p.dangerInk, decoration: TextDecoration.lineThrough),
        ),
      );
      spans.add(const TextSpan(text: ' '));
      spans.add(
        TextSpan(
          text: f.replacement,
          recognizer: accept,
          style: TextStyle(backgroundColor: p.goodTint, color: p.goodInk, fontWeight: FontWeight.w700),
        ),
      );
      at = f.end;
    }
    spans.add(TextSpan(text: text.substring(at)));
    return Text.rich(TextSpan(children: spans), style: style);
  }

  Widget _kevinRow() {
    final p = context.mail;
    final busy = _kevinWorking;
    return Container(
      color: p.tint,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      child: SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: Row(
          children: [
            const KevinOctopus(size: 28),
            const SizedBox(width: 8),
            for (final (label, run) in [
              ('Proofread', _proofread),
              ('Shorter', () => _kevin('shorter')),
              ('Friendlier', () => _kevin('friendlier')),
              ('More formal', () => _kevin('more_formal')),
            ])
              Padding(
                padding: const EdgeInsets.only(right: 8),
                child: SoftButton(label: label, onPressed: busy ? null : run),
              ),
            if (_kevinWrote != null) ReportKevinButton(feature: 'Writing', kevinWords: _kevinWrote!),
          ],
        ),
      ),
    );
  }

  /// Kevin's fixes as plain lines, for a report.
  static String _fixWords(List<Fix> fixes) {
    final lines = <String>[];
    for (final fix in fixes) {
      lines.add('"${fix.original}" → "${fix.replacement}"');
    }
    return lines.join('\n');
  }

  Widget _fixBar() {
    final p = context.mail;
    final n = _fixes!.length;
    return Container(
      padding: const EdgeInsets.fromLTRB(14, 6, 6, 6),
      decoration: BoxDecoration(
        color: p.chip,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: p.tintEdge),
      ),
      // Two rows, so the report flag fits beside the buttons on a phone.
      child: Column(
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  'Proofread: Kevin suggests ${n == 1 ? '1 fix' : '$n fixes'}',
                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: p.chipInk),
                ),
              ),
              ReportKevinButton(feature: 'Proofread', kevinWords: _fixWords(_fixes!)),
            ],
          ),
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              TextButton(onPressed: () => setState(() => _fixes = null), child: const Text('Dismiss')),
              FilledButton(
                onPressed: () => _accept(_fixes!),
                style: FilledButton.styleFrom(
                  backgroundColor: p.accent,
                  foregroundColor: p.onAccent,
                  shape: const StadiumBorder(),
                ),
                child: const Text('Accept all', style: TextStyle(fontWeight: FontWeight.w800)),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _helpPanel({bool inline = false}) {
    final p = context.mail;
    final busy = _kevinWorking;
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 16),
      decoration: inline
          ? BoxDecoration(color: p.tint, borderRadius: BorderRadius.circular(20))
          : BoxDecoration(
              color: p.tint,
              borderRadius: const BorderRadius.vertical(top: Radius.circular(24)),
              border: Border(top: BorderSide(color: p.tintEdge)),
            ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const KevinOctopus(size: 32),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Help me write',
                      style: TextStyle(fontSize: 15, fontWeight: FontWeight.w800, color: p.ink),
                    ),
                    Text(
                      'Kevin writes into your draft. Only you can send.',
                      style: TextStyle(fontSize: 12, color: p.chipInk),
                    ),
                  ],
                ),
              ),
              if (_kevinWrote != null) ReportKevinButton(feature: 'Writing', kevinWords: _kevinWrote!),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: PillField(
                  hint: 'Tell Kevin what to say',
                  controller: _prompt,
                  height: 44,
                  onSubmitted: (_) => _kevin('write'),
                ),
              ),
              const SizedBox(width: 8),
              AccentButton(label: 'Write', onPressed: busy ? null : () => _kevin('write')),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (!inline) SoftButton(label: 'Proofread', onPressed: busy ? null : _proofread),
              SoftButton(label: 'Shorter', onPressed: busy ? null : () => _kevin('shorter')),
              SoftButton(label: 'Friendlier', onPressed: busy ? null : () => _kevin('friendlier')),
              SoftButton(label: 'More formal', onPressed: busy ? null : () => _kevin('more_formal')),
            ],
          ),
        ],
      ),
    );
  }
}

/// What someone typed under To: the email addresses in it, and the rest.
class TypedRecipients {
  const TypedRecipients(this.addresses, this.wrong);
  final List<Address> addresses;
  final List<String> wrong;

  // The same rule as the server's (server/kevinmail/api/validate.py).
  static final _email = RegExp(r'^[^\s@<>,;"]+@[^\s@<>,;"]+$');

  // "Dana Whitfield <dana@example.com>", as other mail apps copy it.
  static final _named = RegExp(r'^([^<>]*)<([^<>]*)>$');

  factory TypedRecipients.read(String text) {
    final addresses = <Address>[];
    final wrong = <String>[];
    for (final part in _parts(text)) {
      final named = _named.firstMatch(part.trim());
      if (named != null && _email.hasMatch(named.group(2)!.trim())) {
        final name = named.group(1)!.replaceAll('"', '').trim();
        addresses.add(Address(name: name, email: named.group(2)!.trim()));
        continue;
      }
      for (final word in part.split(RegExp(r'\s+'))) {
        if (word.isEmpty) continue;
        if (_email.hasMatch(word)) {
          addresses.add(Address(email: word));
        } else {
          wrong.add(word);
        }
      }
    }
    return TypedRecipients(addresses, wrong);
  }

  /// Splits at commas, semicolons and line ends, but not inside quotes:
  /// Outlook copies "Whitfield, Dana" <dana@example.com>.
  static List<String> _parts(String text) {
    final parts = <String>[];
    var part = '';
    var inQuotes = false;
    for (final character in text.split('')) {
      if (character == '"') inQuotes = !inQuotes;
      if (!inQuotes && const {',', ';', '\n'}.contains(character)) {
        parts.add(part);
        part = '';
      } else {
        part += character;
      }
    }
    return [...parts, part];
  }
}

/// The fixes that really fit [text], with offsets in Dart's UTF-16 units and
/// no overlaps. The server counts characters (code points), so an emoji
/// earlier in the draft shifts Dart's offsets; a fix whose original text
/// isn't where it says is looked for nearby, and dropped if not found.
List<Fix> usableFixes(String text, Iterable<Fix> fixes) {
  // Code point index -> UTF-16 index.
  final cpToUnit = <int>[];
  for (var i = 0; i < text.length; i++) {
    final u = text.codeUnitAt(i);
    if (u >= 0xDC00 && u <= 0xDFFF && i > 0) continue; // low surrogate
    cpToUnit.add(i);
  }
  cpToUnit.add(text.length);

  (int, int)? place(Fix f) {
    if (f.original.isEmpty) return null;
    bool at(int s) => s >= 0 && s + f.original.length <= text.length && text.startsWith(f.original, s);
    if (at(f.start) && f.end - f.start == f.original.length) return (f.start, f.end);
    final s = f.start >= 0 && f.start < cpToUnit.length ? cpToUnit[f.start] : f.start;
    if (at(s)) return (s, s + f.original.length);
    final near = text.indexOf(f.original, (s - 16).clamp(0, text.length));
    if (near >= 0 && (near - s).abs() <= 16) return (near, near + f.original.length);
    return null;
  }

  final placed = <Fix>[];
  for (final f in fixes) {
    final p = place(f);
    if (p != null) {
      placed.add(Fix(start: p.$1, end: p.$2, original: f.original, replacement: f.replacement, why: f.why));
    }
  }
  placed.sort((a, b) => a.start - b.start);
  final out = <Fix>[];
  for (final f in placed) {
    if (out.isEmpty || f.start >= out.last.end) out.add(f);
  }
  return out;
}
