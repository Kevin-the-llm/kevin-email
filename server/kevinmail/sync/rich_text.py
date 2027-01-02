"""rich_text.py -- what a person writes, as HTML and back.

The app sends plain text and which parts of it are bold, italic and so on. It
never handles HTML: a message gets its HTML here, and a saved draft is read
back into text and formats here.

A list is lines that start with "• ", or with "1. ", "2. " and so on.
"""
from __future__ import annotations

import html
import itertools
import re
from html.parser import HTMLParser

from ..models import TEXT_STYLES, TextFormat
from .parser import QUOTE_CLASS

BULLET = "• "
_NUMBER = re.compile(r"(\d{1,3})\. ")
_WEB_ADDRESS = re.compile(r"https?://[^\s<>\"]*[^\s<>\".,;:!?')\]]", re.I)
_SPACES = re.compile(r"[ \t\r\n]+")
NO_BREAK_SPACE = "\xa0"

_TAG_OF_STYLE = {"bold": "b", "italic": "i", "underline": "u", "strikethrough": "s"}
_STYLE_OF_TAG = {"b": "bold", "strong": "bold", "i": "italic", "em": "italic", "u": "underline",
                 "ins": "underline", "s": "strikethrough", "strike": "strikethrough",
                 "del": "strikethrough"}
_BLOCK_TAGS = {"div", "p", "ul", "ol", "blockquote", "pre", "table", "tr", "center",
               "h1", "h2", "h3", "h4", "h5", "h6"}
_QUOTE_START = re.compile(r'<div class="%s"' % QUOTE_CLASS)
_LINE_BREAK_BEFORE_QUOTE = "<br />"


# ---- text to HTML ---------------------------------------------------------

def to_html(text: str, formats: list[TextFormat]) -> str:
    """One <div> for each line, as Gmail writes them, and lists as lists."""
    lines = _styled_lines(text, formats)
    list_tags = _list_tags(text.split("\n"))
    out = []
    for tag, group in itertools.groupby(zip(list_tags, lines), key=lambda pair: pair[0]):
        group_lines = [line for _, line in group]
        if tag is None:
            out += ["<div>%s</div>" % (_line_html(line) or "<br>") for line in group_lines]
            continue
        items = ["<li>%s</li>" % _line_html(_without_marker(line)) for line in group_lines]
        out.append("<%s>%s</%s>" % (tag, "".join(items), tag))
    return "".join(out)


def _styled_lines(text: str, formats: list[TextFormat]) -> list[list[tuple[str, tuple]]]:
    """Each line as [(character, its styles)]."""
    marks = {style: bytearray(len(text)) for style in TEXT_STYLES}
    for part in formats:
        end = min(part.end, len(text))
        if part.start < end:
            marks[part.style][part.start:end] = b"\1" * (end - part.start)
    lines = [[]]
    for index, character in enumerate(text):
        if character == "\n":
            lines.append([])
            continue
        styles = tuple(style for style in TEXT_STYLES if marks[style][index])
        lines[-1].append((character, styles))
    return lines


def _list_tags(lines: list[str]) -> list[str | None]:
    """"ul", "ol" or None for each line. Numbers make a list only when they
    count up from 1: "5. May" alone is a date."""
    tags = []
    next_number = 1
    for line in lines:
        number = _NUMBER.match(line)
        if number and int(number.group(1)) == next_number:
            tags.append("ol")
            next_number += 1
            continue
        next_number = 1
        tags.append("ul" if line.startswith(BULLET) else None)
    return tags


def _without_marker(line: list[tuple[str, tuple]]) -> list[tuple[str, tuple]]:
    """A list item without its bullet or number."""
    first_space = [character for character, _ in line].index(" ")
    return line[first_space + 1:]


def _line_html(line: list[tuple[str, tuple]]) -> str:
    out = []
    for styles, group in itertools.groupby(line, key=lambda pair: pair[1]):
        part = _with_links("".join(character for character, _ in group))
        for style in styles:
            tag = _TAG_OF_STYLE[style]
            part = "<%s>%s</%s>" % (tag, part, tag)
        out.append(part)
    joined = "".join(out)
    if joined.startswith(" "):
        joined = NO_BREAK_SPACE + joined[1:]
    return joined


def _with_links(text: str) -> str:
    """Escaped text, with a link around each web address."""
    out = []
    position = 0
    for address in _WEB_ADDRESS.finditer(text):
        out.append(_escaped(text[position:address.start()]))
        escaped = html.escape(address.group())
        out.append('<a href="%s">%s</a>' % (escaped, escaped))
        position = address.end()
    out.append(_escaped(text[position:]))
    return "".join(out)


def _escaped(text: str) -> str:
    """Escaped, with the spaces that HTML would run together kept apart."""
    text = text.replace("\t", "    ").replace("  ", " " + NO_BREAK_SPACE)
    return html.escape(text, quote=False)


# ---- HTML to text ---------------------------------------------------------

def split_quote(body_html: str) -> tuple[str, str | None]:
    """(what the person wrote, the quoted message or None) of a draft's
    sanitized HTML. All from the quote on belongs to it."""
    start = _QUOTE_START.search(body_html)
    if start is None:
        return body_html, None
    own = body_html[:start.start()].removesuffix(_LINE_BREAK_BEFORE_QUOTE)
    return own, body_html[start.start():]


def from_html(body_html: str) -> tuple[str, list[TextFormat]]:
    """The text and formats that to_html() made this from. Styles that the app
    does not have, such as colors, are left out."""
    reader = _Reader()
    reader.feed(body_html)
    reader.close()
    return reader.result()


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[list[tuple[str, tuple]]] = []
        self.line: list[tuple[str, tuple]] = []
        self.has_words = False          # a list marker alone doesn't count
        self.open_styles: list[str] = []
        self.lists: list[int | None] = []    # the next number, or None for bullets

    def handle_starttag(self, tag, attrs):
        if tag in _STYLE_OF_TAG:
            self.open_styles.append(_STYLE_OF_TAG[tag])
        elif tag == "br":
            self._end_line()
        elif tag == "li":
            if self.line:
                self._end_line()
            self._add(self._next_marker(), ())
        elif tag in _BLOCK_TAGS:
            if self.has_words:
                self._end_line()
            if tag in ("ul", "ol"):
                self.lists.append(1 if tag == "ol" else None)

    def handle_endtag(self, tag):
        if tag in _STYLE_OF_TAG:
            if _STYLE_OF_TAG[tag] in self.open_styles:
                self.open_styles.remove(_STYLE_OF_TAG[tag])
        elif tag == "li":
            if self.line:
                self._end_line()
        elif tag in _BLOCK_TAGS:
            if self.has_words:
                self._end_line()
            if tag in ("ul", "ol") and self.lists:
                self.lists.pop()

    def handle_data(self, data):
        words = _SPACES.sub(" ", data)
        last_character = self.line[-1][0] if self.line else " "
        if last_character == " ":
            words = words.removeprefix(" ")
        if words:
            self._add(words, tuple(s for s in TEXT_STYLES if s in self.open_styles))
            self.has_words = True

    def _add(self, words: str, styles: tuple) -> None:
        self.line += [(character, styles) for character in words]

    def _next_marker(self) -> str:
        number = self.lists[-1] if self.lists else None
        if number is None:
            return BULLET
        self.lists[-1] = number + 1
        return "%d. " % number

    def _end_line(self) -> None:
        self.lines.append(self.line)
        self.line = []
        self.has_words = False

    def result(self) -> tuple[str, list[TextFormat]]:
        if self.line:
            self._end_line()
        characters = []
        for line in self.lines:
            characters += line + [("\n", ())]
        characters = characters[:-1]
        text = "".join(character for character, _ in characters).replace(NO_BREAK_SPACE, " ")
        return text, _formats_of([styles for _, styles in characters])


def _formats_of(styles_by_character: list[tuple]) -> list[TextFormat]:
    formats = []
    for style in TEXT_STYLES:
        position = 0
        for is_styled, group in itertools.groupby(styles_by_character, key=lambda s: style in s):
            end = position + len(list(group))
            if is_styled:
                formats.append(TextFormat(position, end, style))
            position = end
    return sorted(formats, key=lambda f: (f.start, f.end))
