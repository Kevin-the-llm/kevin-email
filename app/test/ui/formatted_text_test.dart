// The editor's text: styles stay with their letters, and lists go on.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/models.dart';
import 'package:kevinmail/ui/formatted_text.dart';

/// What a keyboard does: puts [words] in at the cursor.
void type(FormattedTextController controller, String words) {
  final selection = controller.selection;
  controller.value = TextEditingValue(
    text: controller.text.replaceRange(selection.start, selection.end, words),
    selection: TextSelection.collapsed(offset: selection.start + words.length),
  );
}

void backspace(FormattedTextController controller) {
  final cursor = controller.selection.start;
  controller.value = TextEditingValue(
    text: controller.text.replaceRange(cursor - 1, cursor, ''),
    selection: TextSelection.collapsed(offset: cursor - 1),
  );
}

void select(FormattedTextController controller, int start, [int? end]) =>
    controller.selection = TextSelection(baseOffset: start, extentOffset: end ?? start);

/// The styled parts, as "bold: words".
List<String> styled(FormattedTextController controller) {
  final characters = controller.text.runes.toList();
  return [
    for (final format in controller.formats())
      '${format.mark.name}: ${String.fromCharCodes(characters.sublist(format.start, format.end))}',
  ];
}

void main() {
  late FormattedTextController controller;

  setUp(() {
    controller = FormattedTextController();
    addTearDown(controller.dispose);
  });

  test('bold for what is typed next, until it is turned off', () {
    controller.write('Hi ');
    controller.toggleMark(TextMark.bold);
    type(controller, 'D');
    type(controller, 'ana');
    controller.toggleMark(TextMark.bold);
    type(controller, ', hello');
    expect(styled(controller), ['bold: Dana']);
  });

  test('a selection gets a style, and loses it again', () {
    controller.write('👍 Hi Dana');
    select(controller, 3, 5);
    controller.toggleMark(TextMark.italic);
    expect(styled(controller), ['italic: Hi']);
    expect(controller.formats().single.start, 2, reason: 'the server counts an emoji as one');
    expect(controller.marksHere, {TextMark.italic});
    controller.toggleMark(TextMark.italic);
    expect(styled(controller), isEmpty);
  });

  test('styles move along with their letters', () {
    controller.write('one two', const [TextFormat(start: 4, end: 7, mark: TextMark.bold)]);
    select(controller, 0);
    type(controller, 'a');
    controller.replace(1, 4, 'nother one');
    expect(controller.text, 'another one two');
    expect(styled(controller), ['bold: two']);
  });

  test('typing the same letter twice keeps the style where it was', () {
    controller.write('aa', const [TextFormat(start: 1, end: 2, mark: TextMark.bold)]);
    select(controller, 1);
    type(controller, 'a');
    expect(controller.formats().single.start, 2);
  });

  test('Enter goes on with a list, and ends it in an empty item', () {
    controller.write('milk');
    controller.toggleList(ListKind.numbers);
    expect(controller.text, '1. milk');
    type(controller, '\n');
    type(controller, 'eggs');
    type(controller, '\n');
    expect(controller.text, '1. milk\n2. eggs\n3. ');
    type(controller, '\n');
    type(controller, 'Bye');
    expect(controller.text, '1. milk\n2. eggs\nBye');
  });

  test('numbers count on after an item in the middle', () {
    controller.write('1. milk\n2. eggs');
    select(controller, '1. milk'.length);
    type(controller, '\n');
    type(controller, 'tea');
    expect(controller.text, '1. milk\n2. tea\n3. eggs');
  });

  test('the list buttons change the selected lines, and back', () {
    controller.write('milk\neggs\nBye');
    select(controller, 1, 7);
    controller.toggleList(ListKind.bullets);
    expect(controller.text, '• milk\n• eggs\nBye');
    controller.toggleList(ListKind.numbers);
    expect(controller.text, '1. milk\n2. eggs\nBye');
    controller.toggleList(ListKind.numbers);
    expect(controller.text, 'milk\neggs\nBye');
  });

  test('a list can start on an empty line, and Backspace takes its marker away', () {
    controller.toggleList(ListKind.bullets);
    expect((controller.text, controller.selection.start), ('• ', 2));
    backspace(controller);
    expect(controller.text, '');
  });

  test('a date is not a list', () {
    controller.write('5. May');
    controller.selection = const TextSelection.collapsed(offset: 6);
    backspace(controller);
    expect(controller.text, '5. Ma');
  });
}
