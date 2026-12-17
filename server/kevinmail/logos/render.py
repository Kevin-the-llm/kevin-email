"""render.py -- turn a logo's SVG into a small PNG for the notification.

The phone only ever gets a PNG, so it never parses a stranger's SVG. The SVG
is checked first (BIMI's SVG Tiny PS has no scripts, images or entities, so
anything with them is refused), then drawn by resvg, a Rust renderer that
loads no fonts here and fetches nothing.
"""
from __future__ import annotations

import xml.etree.ElementTree as ElementTree

import resvg_py

ICON_PIXELS = 192
MAX_SVG_BYTES = 64 * 1024
REFUSED_MARKUP = ("<!doctype", "<!entity", "<script", "<image", "<foreignobject",
                  "javascript:", "<iframe")


class UnsafeSvg(Exception):
    """The SVG is too big, broken or holds something a logo never needs."""


def check_svg(svg: bytes) -> str:
    """The SVG as text, if it is small, well formed and has nothing unsafe."""
    if len(svg) > MAX_SVG_BYTES:
        raise UnsafeSvg("too large")
    try:
        text = svg.decode("utf-8")
    except UnicodeDecodeError:
        raise UnsafeSvg("not UTF-8") from None
    lowered = text.lower()
    for markup in REFUSED_MARKUP:
        if markup in lowered:
            raise UnsafeSvg("refused markup")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        raise UnsafeSvg("not well formed") from None
    if not root.tag.endswith("svg"):
        raise UnsafeSvg("not an SVG")
    return text


def svg_to_png(svg: bytes) -> bytes:
    """A square PNG of the logo on white, as Gmail shows it."""
    text = check_svg(svg)
    try:
        return bytes(resvg_py.svg_to_bytes(svg_string=text, width=ICON_PIXELS,
                                           height=ICON_PIXELS, background="#ffffff",
                                           skip_system_fonts=True))
    except ValueError:
        raise UnsafeSvg("could not draw it") from None
