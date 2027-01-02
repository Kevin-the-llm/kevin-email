// The text of an email with bold, italic, underline, strikethrough and lists.
//
// The text itself stays plain: a list is lines that start with "• " or "1. ",
// and the styles are kept beside it. The server makes the HTML
// (server/kevinmail/sync/rich_text.py), so the app never handles any.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../data/models.dart';
import 'look.dart';

const _bullet = '• ';
final _numberMarker = RegExp(r'^\d{1,3}\. ');
final _listMarker = RegExp(r'^(• |\d{1,3}\. )');

/// What is left of a marker once its space is deleted.
final _brokenMarker = RegExp(r'^(•|\d{1,3}\.)$');

/// The server refuses more.
const _mostFormats = 1000;

enum ListKind { bullets, numbers }

/// One edit of a text: [inserted] took the place of everything from [start] to [end].
class TextEdit {
  const TextEdit(this.start, this.end, this.inserted);
  final int start, end;
  final String inserted;

  /// What changed between [before] and [after]. The cursor tells which of two
  /// equal letters is the new one.
  factory TextEdit.between(String before, TextEditingValue after) {
    final cursor = after.selection.isValid ? after.selection.end : after.text.length;
    final shortest = before.length < after.text.length ? before.length : after.text.length;
    final afterCursor = after.text.length - cursor;
    final longestEnd = shortest < afterCursor ? shortest : afterCursor;
    var sameAtEnd = 0;
    while (sameAtEnd < longestEnd &&
        before[before.length - 1 - sameAtEnd] == after.text[after.text.length - 1 - sameAtEnd]) {
      sameAtEnd++;
    }
    var start = 0;
    while (start < shortest - sameAtEnd && before[start] == after.text[start]) {
      start++;
    }
    return TextEdit(start, before.length - sameAtEnd, after.text.substring(start, after.text.length - sameAtEnd));
  }
}

/// Keeps the style of every character while the person types.
class FormattedTextController extends TextEditingController {
  /// One entry for each UTF-16 unit of [text].
  List<Set<TextMark>> _marks = [];

  /// What the next typed letter gets, when the person chose that.
  Set<TextMark>? _chosen;

  @override
  set value(TextEditingValue newValue) {
    final edit = TextEdit.between(text, newValue);
    final isSameText = newValue.text == text;
    if (isSameText) {
      if (newValue.selection != selection) _chosen = null;
      super.value = newValue;
      return;
    }
    _marks.replaceRange(edit.start, edit.end, _repeat(_marksForTyping(edit), edit.inserted.length));
    final cursor = newValue.selection.isValid ? newValue.selection.end : newValue.text.length;
    super.value = newValue;
    _continueList(edit, cursor);
  }

  static List<Set<TextMark>> _repeat(Set<TextMark> marks, int count) => List.filled(count, marks, growable: true);

  Set<TextMark> _marksForTyping(TextEdit edit) {
    if (_chosen != null) return _chosen!;
    if (edit.start > 0) return _marks[edit.start - 1];
    return edit.end > edit.start ? _marks[edit.start] : const {};
  }

  /// Puts [words] in with their [formats], in place of everything.
  void write(String words, [List<TextFormat> formats = const []]) {
    _chosen = null;
    _marks = _marksFrom(words, formats);
    super.value = TextEditingValue(
      text: words,
      selection: TextSelection.collapsed(offset: words.length),
    );
  }

  /// Changes a part of the text. The rest keeps its styles, and the cursor its place.
  void replace(int start, int end, String words) {
    final marks = start > 0 ? _marks[start - 1] : const <TextMark>{};
    _marks.replaceRange(start, end, _repeat(marks, words.length));
    int moved(int offset) {
      if (offset <= start) return offset;
      if (offset >= end) return offset + words.length - (end - start);
      return start + words.length;
    }

    super.value = TextEditingValue(
      text: text.replaceRange(start, end, words),
      selection: selection.isValid
          ? TextSelection(baseOffset: moved(selection.baseOffset), extentOffset: moved(selection.extentOffset))
          : selection,
    );
  }

  // ---- styles

  /// The styles at the cursor, or of everything that is selected.
  Set<TextMark> get marksHere {
    if (_chosen != null) return _chosen!;
    if (!selection.isValid) return const {};
    if (selection.isCollapsed) return selection.start == 0 ? const {} : _marks[selection.start - 1];
    return _marks.sublist(selection.start, selection.end).reduce((some, more) => some.intersection(more));
  }

  /// Turns [mark] on or off for what is selected, or for what is typed next.
  void toggleMark(TextMark mark) {
    final isOn = marksHere.contains(mark);
    Set<TextMark> changed(Set<TextMark> marks) => isOn ? marks.difference({mark}) : marks.union({mark});
    if (!selection.isValid || selection.isCollapsed) {
      _chosen = changed(marksHere);
    } else {
      for (var i = selection.start; i < selection.end; i++) {
        _marks[i] = changed(_marks[i]);
      }
    }
    notifyListeners();
  }

  /// The styled parts of the first [length] units of the text, as the server
  /// counts them: in characters, where an emoji is one.
  List<TextFormat> formats({int? length}) {
    final end = length ?? text.length;
    final found = <TextFormat>[];
    for (final mark in TextMark.values) {
      int? start;
      var character = 0;
      for (var i = 0; i < end; i++) {
        final isStyled = _marks[i].contains(mark);
        if (isStyled) start ??= character;
        if (!isStyled && start != null) {
          found.add(TextFormat(start: start, end: character, mark: mark));
          start = null;
        }
        if (!_isSecondHalf(text.codeUnitAt(i))) character++;
      }
      if (start != null) found.add(TextFormat(start: start, end: character, mark: mark));
    }
    return found.take(_mostFormats).toList();
  }

  static List<Set<TextMark>> _marksFrom(String words, List<TextFormat> formats) {
    final marks = <Set<TextMark>>[];
    var character = -1;
    for (final unit in words.codeUnits) {
      if (!_isSecondHalf(unit)) character++;
      marks.add({
        for (final format in formats)
          if (format.start <= character && character < format.end) format.mark,
      });
    }
    return marks;
  }

  /// An emoji is two units long in Dart.
  static bool _isSecondHalf(int unit) => unit >= 0xDC00 && unit <= 0xDFFF;

  // ---- lists

  int _lineStart(int offset) => offset == 0 ? 0 : text.lastIndexOf('\n', offset - 1) + 1;

  int _lineEnd(int offset) {
    final newline = text.indexOf('\n', offset);
    return newline < 0 ? text.length : newline;
  }

  String _lineAt(int start) => text.substring(start, _lineEnd(start));

  static ListKind? _kindOf(String line) {
    if (line.startsWith(_bullet)) return ListKind.bullets;
    return _numberMarker.hasMatch(line) ? ListKind.numbers : null;
  }

  /// The kind of list that the cursor is in.
  ListKind? get listHere => selection.isValid ? _kindOf(_lineAt(_lineStart(selection.start))) : null;

  /// Makes the selected lines a list, or plain lines when they are one already.
  void toggleList(ListKind kind) {
    if (!selection.isValid) selection = TextSelection.collapsed(offset: text.length);
    final removes = listHere == kind;
    final first = _lineStart(selection.start);
    var start = first;
    var number = 1;
    while (true) {
      final old = _listMarker.stringMatch(_lineAt(start)) ?? '';
      final marker = kind == ListKind.bullets ? _bullet : '${number++}. ';
      _replaceMarker(start, old, removes ? '' : marker);
      final end = _lineEnd(start);
      if (end >= selection.end) break;
      start = end + 1;
    }
    _renumber(first);
  }

  /// A marker goes before the cursor, also when that is at the start of the line.
  void _replaceMarker(int lineStart, String old, String marker) {
    final cursorWasAtStart = selection.isCollapsed && selection.start == lineStart;
    replace(lineStart, lineStart + old.length, marker);
    if (cursorWasAtStart) selection = TextSelection.collapsed(offset: lineStart + marker.length);
  }

  /// Enter in a list starts the next item, and in an empty item ends the list.
  /// Backspace after a marker takes the whole marker away.
  void _continueList(TextEdit edit, int cursor) {
    final isBackspace = edit.inserted.isEmpty && edit.end - edit.start == 1;
    if (isBackspace) _removeBrokenMarker(edit.start);
    if (edit.inserted != '\n') return;
    final start = _lineStart(edit.start);
    final line = text.substring(start, edit.start);
    final marker = _listMarker.stringMatch(line);
    if (marker == null) return;
    if (line == marker) {
      replace(start, edit.start + 1, '');
      selection = TextSelection.collapsed(offset: start);
      return;
    }
    final next = _kindOf(line) == ListKind.bullets ? _bullet : '${int.parse(marker.split('.').first) + 1}. ';
    replace(cursor, cursor, next);
    selection = TextSelection.collapsed(offset: cursor + next.length);
    _renumber(start);
  }

  void _removeBrokenMarker(int cursor) {
    final start = _lineStart(cursor);
    if (_brokenMarker.hasMatch(text.substring(start, cursor))) replace(start, cursor, '');
  }

  /// Counts the numbered lines around [lineStart] up from 1 again. Numbers that
  /// didn't start at 1 were not a list: "5. May" stays.
  void _renumber(int lineStart) {
    var start = lineStart;
    while (start > 0 && _kindOf(_lineAt(_lineStart(start - 1))) == ListKind.numbers) {
      start = _lineStart(start - 1);
    }
    if (!_lineAt(start).startsWith('1. ')) return;
    for (var number = 1; _kindOf(_lineAt(start)) == ListKind.numbers; number++) {
      final old = _numberMarker.stringMatch(_lineAt(start))!;
      if (old != '$number. ') replace(start, start + old.length, '$number. ');
      if (_lineEnd(start) == text.length) return;
      start = _lineEnd(start) + 1;
    }
  }

  // ---- on screen

  @override
  TextSpan buildTextSpan({required BuildContext context, TextStyle? style, required bool withComposing}) {
    final composing = withComposing && value.isComposingRangeValid ? value.composing : TextRange.empty;
    bool isComposing(int i) => composing.start <= i && i < composing.end;
    final spans = <TextSpan>[];
    var start = 0;
    for (var i = 1; i <= text.length; i++) {
      final continues =
          i < text.length && _sameMarks(_marks[i], _marks[start]) && isComposing(i) == isComposing(start);
      if (continues) continue;
      spans.add(TextSpan(text: text.substring(start, i), style: _styleOf(_marks[start], isComposing(start))));
      start = i;
    }
    return TextSpan(style: style, children: spans);
  }

  static bool _sameMarks(Set<TextMark> some, Set<TextMark> others) =>
      some.length == others.length && some.containsAll(others);

  static TextStyle _styleOf(Set<TextMark> marks, bool isComposing) => TextStyle(
    fontWeight: marks.contains(TextMark.bold) ? FontWeight.w800 : null,
    fontStyle: marks.contains(TextMark.italic) ? FontStyle.italic : null,
    decoration: TextDecoration.combine([
      if (marks.contains(TextMark.underline) || isComposing) TextDecoration.underline,
      if (marks.contains(TextMark.strikethrough)) TextDecoration.lineThrough,
    ]),
  );
}

/// The buttons that style what is being written.
class FormatBar extends StatelessWidget {
  const FormatBar(this.controller, {super.key});
  final FormattedTextController controller;

  @override
  Widget build(BuildContext context) => TextFieldTapRegion(
    // Part of the field, so a tap here doesn't take the cursor out of it.
    child: ListenableBuilder(
      listenable: controller,
      builder: (context, _) => SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: Row(
          children: [
            _markButton(context, TextMark.bold, 'Bold', Icons.format_bold),
            _markButton(context, TextMark.italic, 'Italic', Icons.format_italic),
            _markButton(context, TextMark.underline, 'Underline', Icons.format_underlined),
            _markButton(context, TextMark.strikethrough, 'Strikethrough', Icons.format_strikethrough),
            _listButton(context, ListKind.bullets, 'Bulleted list', Icons.format_list_bulleted),
            _listButton(context, ListKind.numbers, 'Numbered list', Icons.format_list_numbered),
          ],
        ),
      ),
    ),
  );

  Widget _markButton(BuildContext context, TextMark mark, String name, IconData icon) =>
      _button(context, name, icon, controller.marksHere.contains(mark), () => controller.toggleMark(mark));

  Widget _listButton(BuildContext context, ListKind kind, String name, IconData icon) =>
      _button(context, name, icon, controller.listHere == kind, () => controller.toggleList(kind));

  Widget _button(BuildContext context, String name, IconData icon, bool isOn, VoidCallback onPressed) {
    final colors = context.mail;
    return IconButton(
      tooltip: name,
      icon: Icon(icon, size: 22),
      isSelected: isOn,
      style: IconButton.styleFrom(
        foregroundColor: isOn ? colors.chipInk : colors.soft,
        backgroundColor: isOn ? colors.chip : null,
      ),
      onPressed: onPressed,
    );
  }
}

/// Ctrl or Cmd with B, I and U, as in any editor.
class FormatShortcuts extends StatelessWidget {
  const FormatShortcuts({super.key, required this.controller, required this.child});
  final FormattedTextController controller;
  final Widget child;

  static final _markOfKey = {
    LogicalKeyboardKey.keyB: TextMark.bold,
    LogicalKeyboardKey.keyI: TextMark.italic,
    LogicalKeyboardKey.keyU: TextMark.underline,
  };

  @override
  Widget build(BuildContext context) => CallbackShortcuts(
    bindings: {
      for (final MapEntry(key: key, value: mark) in _markOfKey.entries) ...{
        SingleActivator(key, control: true): () => controller.toggleMark(mark),
        SingleActivator(key, meta: true): () => controller.toggleMark(mark),
      },
    },
    child: child,
  );
}
