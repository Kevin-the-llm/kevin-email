"""markup.py -- the schema.org data in a mail's HTML.

Airlines, hotels and ticket shops put their bookings in confirmation mail as
data, because Gmail reads it. It comes in two forms:

  JSON-LD    <script type="application/ld+json">{"@type": "FlightReservation", ...}
  microdata  <div itemscope itemtype="http://schema.org/FlightReservation"> with
             itemprop on the elements inside

Both become plain dicts with an "@type", such as "FlightReservation". A
property that is there more than once becomes a list.
"""
from __future__ import annotations

import dataclasses as dc
import json
from html.parser import HTMLParser

# More than any real confirmation. The rest of a longer mail is not read.
MAX_HTML = 2_000_000
MAX_RESERVATIONS = 20
MAX_DEPTH = 8

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
         "param", "source", "track", "wbr"}
# Where an element keeps its value, when that is not its text.
_VALUE_ATTRIBUTES = ("content", "datetime", "href", "src")


@dc.dataclass
class _OpenElement:
    """An element whose end has not come yet."""
    tag: str
    item: dict | None = None
    # The properties that its text is the value of.
    text_of: list[str] = dc.field(default_factory=list)
    text: list[str] = dc.field(default_factory=list)


class _MarkupReader(HTMLParser):
    """Collects the JSON-LD scripts and the outermost microdata items."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self.items: list[dict] = []
        self._open: list[_OpenElement] = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        attributes = {name: value or "" for name, value in attrs}
        if tag == "script":
            self._in_script = attributes.get("type", "").strip().lower() == "application/ld+json"
            if self._in_script:
                self.scripts.append("")
            return
        element = _OpenElement(tag)
        names = attributes.get("itemprop", "").split()
        if "itemscope" in attributes:
            element.item = {"@type": attributes.get("itemtype", "")}
            self._place_item(names, element.item)
        elif names:
            value = _value_attribute(attributes)
            if value is None:
                element.text_of = names
            else:
                self._set(names, value)
        if tag not in _VOID:
            self._open.append(element)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self._in_script:
            self.scripts[-1] += data
            return
        for element in self._open:
            if element.text_of:
                element.text.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False
            return
        if not any(element.tag == tag for element in self._open):
            return
        while self._open:
            element = self._open.pop()
            if element.text_of:
                self._set(element.text_of, " ".join("".join(element.text).split()))
            if element.tag == tag:
                return

    def _place_item(self, names, item):
        """Puts an item in the one around it, or with the outermost ones."""
        if names and self._item_around() is not None:
            self._set(names, item)
        else:
            self.items.append(item)

    def _item_around(self) -> dict | None:
        for element in reversed(self._open):
            if element.item is not None:
                return element.item
        return None

    def _set(self, names, value):
        item = self._item_around()
        if item is None:
            return
        for name in names:
            if name in item:
                item[name] = [*every(item[name]), value]
            else:
                item[name] = value


def _value_attribute(attributes: dict) -> str | None:
    for name in _VALUE_ATTRIBUTES:
        if name in attributes:
            return attributes[name]
    return None


def every(value) -> list:
    """A property's values, whether there is one, a list of them or none."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def type_of(item: dict) -> str:
    """"FlightReservation", however the sender wrote its address."""
    names = every(item.get("@type"))
    if not names or not isinstance(names[0], str):
        return ""
    return names[0].rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def find_reservations(html_text: str) -> list[dict]:
    """Every schema.org reservation in a mail's HTML, in the order written."""
    reader = _MarkupReader()
    try:
        reader.feed(html_text[:MAX_HTML])
        reader.close()
    except Exception:  # noqa: BLE001 -- broken HTML: what was read so far counts
        pass
    found: list[dict] = []
    for script in reader.scripts:
        try:
            _collect(json.loads(script), found, MAX_DEPTH)
        except (ValueError, RecursionError):
            continue
    _collect(reader.items, found, MAX_DEPTH)
    return found[:MAX_RESERVATIONS]


def _collect(value, found: list[dict], depth: int) -> None:
    """Adds the reservations in value to found. They can be in a list, in a
    @graph, or the parts of a package."""
    if depth == 0:
        return
    for item in every(value):
        if isinstance(item, list):
            _collect(item, found, depth - 1)
            continue
        if not isinstance(item, dict):
            continue
        if type_of(item).endswith("Reservation"):
            found.append(item)
        _collect(item.get("@graph"), found, depth - 1)
        _collect(item.get("subReservation"), found, depth - 1)
