// Search, with filters and the Ask your inbox answer area. An older server has
// no answers: then the area says that they are coming later.
import 'dart:async';

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'look.dart';
import 'report.dart';
import 'thread.dart';
import 'widgets.dart';

/// A question can get Kevin's answer; plain words just search.
bool looksLikeQuestion(String q) {
  final s = q.trim().toLowerCase();
  return s.endsWith('?') ||
      RegExp(r'^(who|what|when|where|why|how|which|did|do|does|is|are|was|can|should)\b').hasMatch(s);
}

class SearchScreen extends StatelessWidget {
  const SearchScreen({super.key, required this.api, this.initial = '', this.from});
  final MailApi api;
  final String initial;

  /// See [SearchView.from].
  final Address? from;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: SearchView(
        api: api,
        initial: initial,
        from: from,
        onBack: () => Navigator.of(context).maybePop(),
        onOpen: (threadId) => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => ThreadScreen(api: api, threadId: threadId),
          ),
        ),
      ),
    ),
  );
}

/// Asks for a label's name. It owns the text box's controller, because the
/// box is still on the screen while the dialog closes.
class _LabelDialog extends StatefulWidget {
  const _LabelDialog({required this.label});
  final String label;

  @override
  State<_LabelDialog> createState() => _LabelDialogState();
}

class _LabelDialogState extends State<_LabelDialog> {
  late final _name = TextEditingController(text: widget.label);

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Label'),
    content: TextField(
      controller: _name,
      autofocus: true,
      decoration: const InputDecoration(hintText: 'For example Receipts'),
    ),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context, ''), child: const Text('Any label')),
      FilledButton(onPressed: () => Navigator.pop(context, _name.text.trim()), child: const Text('Use')),
    ],
  );
}

enum _Dates { any, week, month, year }

class SearchView extends StatefulWidget {
  const SearchView({
    super.key,
    required this.api,
    required this.onOpen,
    this.onBack,
    this.initial = '',
    this.from,
    this.selectedId,
  });
  final MailApi api;
  final ValueChanged<String> onOpen;
  final VoidCallback? onBack;
  final String initial;

  /// Starts with all mail from this sender.
  final Address? from;
  final String? selectedId;

  @override
  State<SearchView> createState() => _SearchViewState();
}

class _SearchViewState extends State<SearchView> {
  late final _q = TextEditingController(text: widget.initial);
  SearchPage? _page;

  /// The search that gave [_page], for its next pages, and its number.
  Future<SearchPage> Function(String? cursor)? _pageSearch;
  int _pageRequest = 0;
  bool _searching = false;
  late Address? _from = widget.from;
  _Dates _dates = _Dates.any;
  bool _attachment = false;
  String? _label;
  String _asked = '';
  AskAnswer? _answer;
  bool _askLater = false, _askBusy = false, _askFailed = false;
  Timer? _debounce;

  @override
  void initState() {
    super.initState();
    if (widget.initial.isNotEmpty || _from != null) _run(isSubmitted: true);
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _q.dispose();
    super.dispose();
  }

  DateTime? get _after => switch (_dates) {
    _Dates.any => null,
    _Dates.week => mailNow().subtract(const Duration(days: 7)),
    _Dates.month => mailNow().subtract(const Duration(days: 31)),
    _Dates.year => mailNow().subtract(const Duration(days: 365)),
  };

  /// Bumped by every search and by Clear; an answer for an older number is dropped.
  int _request = 0;

  /// Searches. Kevin needs a while for an answer, so he is asked only when the
  /// question is complete: sent with Enter or Ask Kevin, or with a question mark.
  Future<void> _run({bool isSubmitted = false}) async {
    _debounce?.cancel();
    final mine = ++_request;
    final q = _q.text.trim();
    if (q != _asked) setState(_forgetAnswer);
    if (q.isEmpty && _from == null && !_attachment && _label == null && _dates == _Dates.any) {
      setState(() {
        _page = null;
        _searching = false;
      });
      return;
    }
    setState(() => _searching = true);
    final search = _searchFor(q);
    final page = await guarded(context, () => search(null));
    if (!mounted || mine != _request) return;
    setState(() {
      _searching = false;
      if (page == null) return;
      _page = page;
      _pageSearch = search;
      _pageRequest = mine;
    });
    final isComplete = isSubmitted || q.endsWith('?');
    final mayAskAgain = isSubmitted && (_askBusy || _askFailed);
    if (looksLikeQuestion(q) && isComplete && (q != _asked || mayAskAgain)) _ask(q);
  }

  void _forgetAnswer() {
    _asked = '';
    _answer = null;
    _askLater = false;
    _askBusy = false;
    _askFailed = false;
  }

  /// A search for [q] with the filters as they are now. The next pages need
  /// the same ones, also when the person has changed them since.
  Future<SearchPage> Function(String? cursor) _searchFor(String q) {
    final from = _from?.email;
    final after = _after;
    final hasAttachment = _attachment ? true : null;
    final label = _label;
    return (cursor) =>
        widget.api.search(q, from: from, after: after, hasAttachment: hasAttachment, label: label, cursor: cursor);
  }

  Future<bool> _loadMore() async {
    final shown = _page!;
    final search = _pageSearch!;
    final next = await guarded(context, () => search(shown.nextCursor));
    if (next == null) return false;
    // Another search has answered meanwhile: its own last row takes over.
    if (!mounted || !identical(shown, _page)) return true;
    setState(() => _page = SearchPage(hits: [...shown.hits, ...next.hits], nextCursor: next.nextCursor));
    return true;
  }

  Future<void> _ask(String q) async {
    setState(() {
      _forgetAnswer();
      _asked = q;
    });
    bool still() => mounted && _asked == q;
    try {
      final a = await widget.api.ask(q);
      if (still()) setState(() => _answer = a);
    } on NotBuiltYet {
      if (still()) setState(() => _askLater = true);
    } on KevinBusy {
      if (still()) setState(() => _askBusy = true);
    } on SignInAgain {
      if (mounted) SignInNeeded.of(context)?.call();
    } catch (_) {
      if (still()) setState(() => _askFailed = true);
    }
  }

  Future<void> _pickFrom() async {
    final senders = <String, Address>{for (final h in _page?.hits ?? const <SearchHit>[]) h.ref.from.email: h.ref.from};
    final picked = await showModalBottomSheet<Address?>(
      context: context,
      showDragHandle: true,
      builder: (c) => ListView(
        shrinkWrap: true,
        children: [
          ListTile(
            title: const Text('Anyone'),
            onTap: () => Navigator.pop(c, const Address(email: '')),
          ),
          for (final a in senders.values)
            ListTile(
              leading: Avatar(a, size: 32),
              title: Text(a.shown),
              subtitle: Text(a.email),
              onTap: () => Navigator.pop(c, a),
            ),
        ],
      ),
    );
    if (picked == null) return;
    setState(() => _from = picked.email.isEmpty ? null : picked);
    _run();
  }

  Future<void> _pickDate() async {
    final picked = await showModalBottomSheet<_Dates>(
      context: context,
      showDragHandle: true,
      builder: (c) => ListView(
        shrinkWrap: true,
        children: [
          for (final (d, words) in const [
            (_Dates.any, 'Any time'),
            (_Dates.week, 'Past week'),
            (_Dates.month, 'Past month'),
            (_Dates.year, 'Past year'),
          ])
            ListTile(title: Text(words), selected: d == _dates, onTap: () => Navigator.pop(c, d)),
        ],
      ),
    );
    if (picked == null) return;
    setState(() => _dates = picked);
    _run();
  }

  Future<void> _pickLabel() async {
    final picked = await showDialog<String>(
      context: context,
      builder: (_) => _LabelDialog(label: _label ?? ''),
    );
    if (picked == null) return;
    setState(() => _label = picked.isEmpty ? null : picked);
    _run();
  }

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final hits = _page?.hits;
    final dateWords = switch (_dates) {
      _Dates.any => 'Date',
      _Dates.week => 'Past week',
      _Dates.month => 'Past month',
      _Dates.year => 'Past year',
    };
    return Column(
      children: [
        Container(
          margin: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          height: 52,
          padding: const EdgeInsets.symmetric(horizontal: 4),
          decoration: BoxDecoration(
            color: p.card,
            border: Border.all(color: p.edge),
            borderRadius: BorderRadius.circular(99),
          ),
          child: Row(
            children: [
              if (widget.onBack != null) BackButton(onPressed: widget.onBack) else const SizedBox(width: 12),
              Expanded(
                child: TextField(
                  controller: _q,
                  autofocus: widget.initial.isEmpty && widget.from == null,
                  textInputAction: TextInputAction.search,
                  onSubmitted: (_) => _run(isSubmitted: true),
                  onChanged: (_) {
                    _debounce?.cancel();
                    _debounce = Timer(const Duration(milliseconds: 400), _run);
                  },
                  style: TextStyle(fontSize: 15, color: p.ink, fontWeight: FontWeight.w600),
                  decoration: const InputDecoration(
                    hintText: 'Search or ask your inbox',
                    isCollapsed: true,
                    border: InputBorder.none,
                  ),
                ),
              ),
              if (_q.text.isNotEmpty)
                IconButton(
                  tooltip: 'Clear search',
                  icon: const Icon(Icons.close),
                  onPressed: () {
                    _debounce?.cancel();
                    _request++;
                    _q.clear();
                    setState(() {
                      _searching = false;
                      _page = null;
                      _forgetAnswer();
                    });
                  },
                ),
            ],
          ),
        ),
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 4),
          child: Row(
            children: [
              for (final (label, on, tap) in [
                (_from == null ? 'From' : 'From ${_from!.shown}', _from != null, _pickFrom),
                (dateWords, _dates != _Dates.any, _pickDate),
                (
                  'Has attachment',
                  _attachment,
                  () {
                    setState(() => _attachment = !_attachment);
                    _run();
                  },
                ),
                (_label ?? 'Label', _label != null, _pickLabel),
              ])
                Padding(
                  padding: const EdgeInsets.only(right: 8),
                  child: SoftButton(label: label, selected: on, onPressed: tap),
                ),
            ],
          ),
        ),
        Expanded(
          child: ListView(
            children: [
              if (_asked.isNotEmpty)
                _answerCard()
              else if (looksLikeQuestion(_q.text))
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
                  child: Align(
                    alignment: Alignment.centerLeft,
                    child: SoftButton(label: 'Ask Kevin', onPressed: () => _run(isSubmitted: true)),
                  ),
                ),
              if (_searching && hits == null)
                Padding(
                  padding: const EdgeInsets.all(24),
                  child: Center(child: CircularProgressIndicator(color: p.accent)),
                ),
              if (hits != null) ...[
                SectionTitle(
                  hits.isEmpty ? 'No messages match' : 'Messages that match',
                  padding: const EdgeInsets.fromLTRB(16, 14, 16, 4),
                ),
                for (final h in hits) _hit(h),
                if (_page?.nextCursor != null)
                  LoadMoreRow(key: ValueKey('more-$_pageRequest-${_page!.nextCursor}'), load: _loadMore),
              ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _answerCard() {
    final p = context.mail;
    final a = _answer;
    final answered = a != null && !_askLater && !_askBusy && !_askFailed;
    return KevinCard(
      margin: const EdgeInsets.fromLTRB(12, 8, 12, 0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const KevinOctopus(size: 28),
              const SizedBox(width: 10),
              Flexible(
                child: Text(
                  "Kevin's answer from your mail",
                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: p.chipInk),
                ),
              ),
              if (a != null && answered) ...[
                const Spacer(),
                ReportKevinButton(feature: 'Answer', kevinWords: a.answer),
              ],
            ],
          ),
          const SizedBox(height: 8),
          if (_askLater)
            Text(
              'Asking your inbox questions is coming later. For now, the messages below match your words.',
              style: TextStyle(fontSize: 14.5, height: 1.4, color: p.ink),
            )
          else if (_askBusy || _askFailed)
            Text(
              _askBusy
                  ? 'Kevin is busy right now. The messages below match your words.'
                  : "Kevin couldn't answer right now. The messages below match your words.",
              style: TextStyle(fontSize: 14.5, color: p.ink),
            )
          else if (a == null)
            Row(
              children: [
                SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2, color: p.chipInk)),
                const SizedBox(width: 10),
                Text(
                  'Kevin is looking…',
                  style: TextStyle(color: p.chipInk, fontWeight: FontWeight.w700),
                ),
              ],
            )
          else ...[
            Text(a.answer, style: TextStyle(fontSize: 15, height: 1.45, color: p.ink)),
            if (a.sources.isNotEmpty) ...[
              const SizedBox(height: 10),
              Text(
                'Kevin read these to answer',
                style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: p.soft),
              ),
              for (final (i, s) in a.sources.indexed)
                InkWell(
                  onTap: () => widget.onOpen(s.threadId),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 8),
                    child: Row(
                      children: [
                        Container(
                          width: 22,
                          height: 22,
                          alignment: Alignment.center,
                          decoration: BoxDecoration(color: p.card, shape: BoxShape.circle),
                          child: Text(
                            '${i + 1}',
                            style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: p.chipInk),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            '${s.from.shown}: ${s.subject}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(fontWeight: FontWeight.w700, color: p.ink),
                          ),
                        ),
                        Text(shortDate(s.date), style: TextStyle(fontSize: 12, color: p.soft)),
                      ],
                    ),
                  ),
                ),
              const SizedBox(height: 4),
              Text('Kevin can be wrong. Open a message to check.', style: TextStyle(fontSize: 12, color: p.soft)),
            ],
          ],
        ],
      ),
    );
  }

  Widget _hit(SearchHit h) {
    final p = context.mail;
    final spans = <TextSpan>[];
    var at = 0;
    for (final (s, e) in h.highlights) {
      if (s < at || e > h.snippet.length || s > e) continue;
      spans.add(TextSpan(text: h.snippet.substring(at, s)));
      spans.add(
        TextSpan(
          text: h.snippet.substring(s, e),
          style: TextStyle(fontWeight: FontWeight.w800, color: p.ink),
        ),
      );
      at = e;
    }
    spans.add(TextSpan(text: h.snippet.substring(at)));
    return Material(
      color: h.ref.threadId == widget.selectedId ? p.tint : Colors.transparent,
      child: InkWell(
        onTap: () => widget.onOpen(h.ref.threadId),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Avatar(h.ref.from),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            h.ref.from.shown,
                            style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: p.ink),
                          ),
                        ),
                        Text(shortDate(h.ref.date), style: TextStyle(fontSize: 12, color: p.soft)),
                      ],
                    ),
                    Text(
                      h.ref.subject,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: p.ink),
                    ),
                    Text.rich(
                      TextSpan(children: spans),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 13.5, color: p.soft),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
