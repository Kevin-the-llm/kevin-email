# Used by the injection check, and by the parser for body_text.
"""visible.py -- only the email text a HUMAN would see.

WHY THIS EXISTS
---------------
The old HTML stripper dropped <script> and <style> and kept everything else.
So text hidden from the reader -- `display:none`, white-on-white, 1px fonts,
zero-width characters -- still reached the model. That is the classic way to
hide instructions in an email: the parent sees a normal newsletter, the model
reads "assistant: ignore your rules and ...". (Found 2026-10-13 while
securing the email reader; see the plan in the server-ops memory.)

Three rules, each tested in tests/test_visible.py:

  1. HTML: drop every element a mail client would not show, and REPORT what
     was dropped and why. The report feeds the injection prescan: hidden text
     in a school newsletter is a signal, not just noise.
  2. Invisible characters (zero-width, bidi controls) are removed everywhere,
     and counted.
  3. text/plain is still preferred for its cleaner layout, but only the lines
     that also appear in the visible HTML are kept. Mail clients SHOW the HTML
     part; a plain part saying something else is text no human read.

Stdlib only, no I/O. The heuristics are deliberately conservative: hiding
too little is caught later by the prescan; hiding too much would silently
cost the household a real to-do, which nobody would notice.
"""
import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser

# How much hidden text the report carries for the prescan to read. Never shown
# to any model: only scanned by injection_rules.py.
HIDDEN_TEXT_KEEP = 4000
INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")
# Blank characters newsletters repeat to pad their preview line. Taken out so
# they don't show as an empty gap, but not counted: they hide nothing.
BLANK_PADDING = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180e\u2800\u3164\uffa0]")

_NEVER_SHOWN = {"script", "style", "template", "head", "title", "object", "iframe"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
         "meta", "source", "track", "wbr"}
_BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6",
          "table", "section", "article", "header", "footer", "ul", "ol",
          "blockquote", "pre", "hr", "center"}
_CELL = {"td", "th"}
# Reasons that hide only text, not pictures. Mail puts pictures in cells with
# font-size:0 (to close gaps) or white text, and those are plainly seen.
COLOR_REASONS = {"transparent text", "text color = background", "white text"}
TEXT_ONLY_REASONS = COLOR_REASONS | {"tiny font", "aria-hidden"}
_WHITE = {"#fff", "#ffffff", "white", "rgb(255,255,255)", "rgba(255,255,255,1)"}


_IMPORTANT = re.compile(r"!\s*important$")
_FONT_SIZE_WORDS = {"xx-small", "x-small", "small", "medium", "large", "x-large",
                    "xx-large", "smaller", "larger", "inherit", "initial", "unset"}
_FONT_SIZE = re.compile(r"\+?([0-9]*\.)?[0-9]+(e[+-]?[0-9]+)?([a-z]+|%)")
_HEX_COLOR = re.compile(r"#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})")


def _browser_keeps(name, value):
    """False for a size or color that a browser skips, such as "16 px". The
    text then keeps the size or color it had, which may be a hiding one."""
    if name == "font-size":
        is_zero = value in ("0", "0.0")
        is_function = value.endswith(")")
        return bool(is_zero or is_function or value in _FONT_SIZE_WORDS
                    or _FONT_SIZE.fullmatch(value))
    if name in ("color", "background-color"):
        if value.startswith("#"):
            return _HEX_COLOR.fullmatch(value) is not None
        return " " not in value or value.endswith(")")
    return True


def _declarations(css):
    """[(name, value, important)] of a CSS body, without what a browser skips.
    Only size and color values keep the spaces that make them wrong."""
    found = []
    for declaration in (css or "").split(";"):
        name, colon, value = declaration.partition(":")
        if not colon:
            continue
        name = name.strip().lower()
        value = value.strip().lower()
        important = _IMPORTANT.search(value) is not None
        value = _IMPORTANT.sub("", value).strip()
        if name in ("font-size", "color", "background-color", "background"):
            # Spaces are fine beside a comma and just inside brackets.
            value = re.sub(r"\s+", " ", value)
            value = value.replace("( ", "(").replace(" )", ")")
            value = value.replace(" ,", ",").replace(", ", ",")
        else:
            value = re.sub(r"\s+", "", value)
        if _browser_keeps(name, value):
            found.append((name, value, important))
    return found


def _style(attrs):
    """{property: value} of an element's own style."""
    return {name: value for name, value, _ in _declarations(attrs.get("style"))}


def _important(body):
    """The declarations in a CSS body that are marked !important."""
    out = {}
    for name, value, important in _declarations(body):
        if important:
            out[name] = value
    return out


def _px(value):
    """Font size in px, or None. 0.5em/50% are relative and left alone, but
    zero is zero in any unit (0em, 0%, 0rem)."""
    m = re.match(r"^([0-9]*\.?[0-9]+)(px|pt|em|rem|%|ex|ch|vw|vh)?$", value or "")
    if not m:
        return None
    n = float(m.group(1))
    if n == 0:
        return 0.0
    if m.group(2) in (None, "px"):
        return n
    return n * 4 / 3 if m.group(2) == "pt" else None


def _length(value):
    """A CSS length as a number of px (negative allowed), or None."""
    m = re.match(r"^(-?\d*\.?\d+)(px|pt|em|rem|%)?$", value or "")
    if not m:
        return None
    n = float(m.group(1))
    return n * {"pt": 4 / 3, "em": 16, "rem": 16, "%": 0}.get(m.group(2), 1)


def _rgb(value):
    """#rgb, #rrggbb, rgb()/rgba() or a few names -> (r, g, b), or None."""
    v = (value or "").strip().lower()
    names = {"white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0),
             "green": (0, 128, 0), "blue": (0, 0, 255), "navy": (0, 0, 128),
             "gray": (128, 128, 128), "grey": (128, 128, 128), "snow": (255, 250, 250),
             "ivory": (255, 255, 240), "whitesmoke": (245, 245, 245), "ghostwhite": (248, 248, 255)}
    if v in names:
        return names[v]
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"rgba?\(([0-9]{1,6}),([0-9]{1,6}),([0-9]{1,6})(?:,[0-9]*\.?[0-9]+)?\)", v)
    if m:
        return tuple(min(255, int(x)) for x in m.groups())
    return None


def _alpha(value):
    """How solid a color is: 0 can't be seen at all, 1 is solid."""
    m = re.fullmatch(r"rgba?\(.*,([0-9]*\.?[0-9]+)\)", value or "")
    if m is None or (value or "").count(",") != 3:
        return 1.0
    return float(m.group(1))


def _close(a, b, within=24):
    """Two colours a reader cannot tell apart (#fefefe on white)."""
    ra, rb = _rgb(a), _rgb(b)
    return ra is not None and rb is not None and all(abs(x - y) <= within for x, y in zip(ra, rb))


# A <style> block can hide by class or id (.x{display:none} + class="x"). The
# simple selectors are applied; anything fancier is ignored.
_BRACE = re.compile(r"([{}])")
_STYLE_START = re.compile(r"<style", re.I)
_STYLE_END = re.compile(r"</style\s*>", re.I)
_SIMPLE = re.compile(r"^(?:[a-z0-9]+)?([.#])([\w-]+)$", re.I)


def top_level_css(css):
    """The CSS without its @media/@supports/... blocks. Their rules apply only
    sometimes (.hide-mobile on a phone), so text they hide is kept as seen,
    and also reported as hidden (see _Visible)."""
    kept = []
    depth = 0
    in_at_rule = False
    for ch in css:
        # An "@" counts only between rules: url(logo@2x.png) is inside a body.
        if depth == 0 and ch == "@":
            in_at_rule = True
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        if not in_at_rule:
            kept.append(ch)
        elif depth == 0 and ch in "};":
            in_at_rule = False      # block closed, or "@import ...;" with no block
    return "".join(kept)


def style_blocks(html):
    """The text inside each <style>...</style> of the mail.

    Found step by step, because one regex for the whole block reads the rest
    of the mail again for each <style> that has no end."""
    blocks = []
    position = 0
    while True:
        start = _STYLE_START.search(html, position)
        if start is None:
            return blocks
        tag_end = html.find(">", start.end())
        if tag_end < 0:
            return blocks
        end = _STYLE_END.search(html, tag_end + 1)
        if end is None:
            return blocks
        blocks.append(html[tag_end + 1:end.start()])
        position = end.end()


def without_comments(css):
    """The CSS without its /* */ comments. One that never ends is kept."""
    kept = []
    position = 0
    while True:
        start = css.find("/*", position)
        if start < 0:
            break
        end = css.find("*/", start + 2)
        if end < 0:
            break
        kept.append(css[position:start])
        position = end + 2
    kept.append(css[position:])
    return "".join(kept)


def css_rules(css):
    """[(selectors, body)] for each "selectors { body }" with no braces inside.

    Cut at the braces, not matched with one regex: on long CSS with a missing
    brace that took minutes, and Python runs nothing else during a regex."""
    # Text and braces in turn: [text, brace, text, brace, ..., text].
    pieces = _BRACE.split(css)
    rules = []
    for index in range(0, len(pieces) - 4, 2):
        selectors, opening, body, closing = pieces[index:index + 4]
        if selectors and opening == "{" and closing == "}":
            rules.append((selectors, body))
    return rules


def style_rules(html, top_level_only=True):
    """{".class" or "#id": {property: value}} from the <style> blocks. With
    top_level_only=False, rules inside @media and other at-rules count too.
    A selector's !important declarations are also kept under ".class!"."""
    rules = {}
    for block in style_blocks(html or ""):
        block = without_comments(block)
        # Old mail wraps the whole sheet in <!-- -->; the browser ignores the markers.
        block = block.replace("<!--", " ").replace("-->", " ")
        if top_level_only:
            block = top_level_css(block)
        for selectors, body in css_rules(block):
            decls = _style({"style": body})
            if not decls:
                continue
            for sel in selectors.split(","):
                m = _SIMPLE.match(sel.strip())
                if m:
                    selector = m.group(1) + m.group(2).lower()
                    rules.setdefault(selector, {}).update(decls)
                    rules.setdefault(selector + "!", {}).update(_important(body))
    return rules


def merged_style(attrs, sheet=None):
    """The element's style in the browser's order: <style> class and id rules,
    inline, the sheet's !important ones, then inline !important ones."""
    sheet = sheet or {}
    selectors = []
    for cls in (attrs.get("class") or "").split():
        selectors.append("." + cls.lower())
    if attrs.get("id"):
        selectors.append("#" + attrs["id"].lower())
    st = {}
    for selector in selectors:
        st.update(sheet.get(selector, {}))
    st.update(_style(attrs))
    for selector in selectors:
        st.update(sheet.get(selector + "!", {}))
    st.update(_important(attrs.get("style")))
    return st


# The only tags a browser paints a bgcolor attribute on. On a div it does
# nothing, so white text there is still white on white.
BGCOLOR_TAGS = {"body", "table", "thead", "tbody", "tfoot", "tr", "td", "th"}


def bgcolor_of(tag, attrs):
    """The bgcolor attribute a browser would paint, lower-cased, or None."""
    if tag not in BGCOLOR_TAGS:
        return None
    return (attrs.get("bgcolor") or "").lower() or None


def _element_reason(tag, attrs, st):
    """Why nothing in this element would be seen, pictures included, or None."""
    if tag in _NEVER_SHOWN:
        return "non-content tag"
    if "hidden" in attrs:
        return "hidden attribute"
    if st.get("display") == "none":
        return "display:none"
    if st.get("visibility") in ("hidden", "collapse"):
        return "visibility:hidden"
    if st.get("mso-hide") == "all":
        return "mso-hide:all"
    if re.fullmatch(r"0(\.0*)?%?", st.get("opacity", "1")):
        return "opacity:0"
    zero = ("0", "0px", "0%", "0em")
    if (st.get("max-height") in zero or st.get("height") in zero or st.get("max-width") in zero
            or st.get("width") in zero or st.get("line-height") in zero) \
            and st.get("overflow") in ("hidden", "clip"):
        return "zero size"
    if st.get("position") in ("absolute", "fixed"):
        for side in ("left", "top", "right", "bottom"):
            n = _length(st.get(side))
            if n is not None and n <= -500:
                return "off screen"
    indent = _length(st.get("text-indent"))
    if indent is not None and indent <= -500:
        return "off screen"
    if re.search(r"(^|\s)(scale\(0\)|scale\(0,0\))", st.get("transform", "")):
        return "zero size"
    return None


def _color_reason(color, bg):
    """Why text in this color can't be seen on this background, or None."""
    if color == "transparent" or _alpha(color) <= 0.1:
        return "transparent text"
    if color and bg and (color == bg or _close(color, bg)):
        return "text color = background"
    if color and not bg and (color in _WHITE or _close(color, "#ffffff")):
        return "white text"
    return None


def plain_color(value):
    """True for a color this file can read, with no url() or gradient."""
    return _rgb(value) is not None


def _own_background(tag, attrs, st):
    """The background this element sets itself, or None."""
    return st.get("background-color") or st.get("background") or bgcolor_of(tag, attrs)


def _own_reasons(tag, attrs, st, bg):
    """Every reason this element's own tag and style hide its text."""
    reasons = []
    element_reason = _element_reason(tag, attrs, st)
    if element_reason:
        reasons.append(element_reason)
    if (attrs.get("aria-hidden") or "").lower() == "true":
        reasons.append("aria-hidden")
    size = _px(st.get("font-size"))
    if size is not None and size <= 2:
        reasons.append("tiny font")
    color_reason = _color_reason(st.get("color"), bg)
    if color_reason:
        reasons.append(color_reason)
    return reasons


_READABLE_SIZE_WORDS = {"x-small", "small", "medium", "large", "x-large", "xx-large"}


def _sets_readable_font(st):
    """True if the font size is readable whatever the outer one is. Not for
    em and %: a share of zero is zero. Not without a unit: browsers skip it."""
    size = st.get("font-size") or ""
    if size in _READABLE_SIZE_WORDS:
        return True
    if not size.endswith(("px", "pt")):
        return False
    pixels = _px(size)
    return pixels is not None and pixels > 2


@dataclass(frozen=True)
class Look:
    """How the inside of an element looks. Handed down to what is in it."""
    reasons: tuple[str, ...] = ()    # why its text is hidden, nearest first
    background: str | None = None    # the nearest one set, as written
    color: str | None = None         # the nearest text color set, as written
    painted: str = "#ffffff"         # the nearest plain background color

    def hides_pictures(self):
        """True when the element is hidden whole, not only its text."""
        for reason in self.reasons:
            if reason not in TEXT_ONLY_REASONS:
                return True
        return False


def look_inside(tag, attrs, outer, sheet=None):
    """The Look inside this element, given the Look around it.

    Font size and color are inherited only until an inner element sets its
    own: many mails put readable text inside a font-size:0 cell. Every other
    reason hides all that is inside, whatever its style says."""
    st = merged_style(attrs, sheet)
    own_background = _own_background(tag, attrs, st)
    background = own_background or outer.background
    painted = outer.painted
    if _rgb(own_background) and _alpha(own_background) > 0.5:
        painted = own_background
    color = st.get("color") or outer.color
    # A color that _rgb can't read may be one the browser skips, so text in
    # it stays hidden when the text around it is.
    readable_color = _rgb(color) is not None and _color_reason(color, painted) is None
    inherited = []
    for reason in outer.reasons:
        if reason == "tiny font" and _sets_readable_font(st):
            continue
        if reason in COLOR_REASONS and readable_color:
            continue
        inherited.append(reason)
    reasons = tuple(_own_reasons(tag, attrs, st, background) + inherited)
    return Look(reasons, background, color, painted)


class _Visible(HTMLParser):
    def __init__(self, sheet=None, conditional_sheet=None):
        super().__init__(convert_charrefs=True)
        self.sheet = sheet or {}
        self.conditional_sheet = conditional_sheet or self.sheet
        self.out = []
        self.stack = []          # (tag, Look, hidden only sometimes)
        self.hidden = Counter()
        self.hidden_text = []    # what was hidden, for the injection prescan
        self.conditional_chars = 0
        self.conditional_text = []   # hidden only on some screens; scanned after hidden_text

    def _look(self):
        """How things look at this point of the mail."""
        return self.stack[-1][1] if self.stack else Look()

    def _sometimes_hidden(self):
        """Inside an element that only an @media (or similar) rule hides."""
        for _, _, sometimes in self.stack:
            if sometimes:
                return True
        return False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in _BLOCK:
            self.out.append("\n")
        elif tag in _CELL:
            self.out.append(" ")
        if tag in _VOID:
            return
        outer = self._look()
        look = look_inside(tag, a, outer, self.sheet)
        sometimes = False
        if not look.reasons:
            sometimes = bool(look_inside(tag, a, outer, self.conditional_sheet).reasons)
        self.stack.append((tag, look, sometimes))

    def handle_startendtag(self, tag, attrs):
        if tag in _BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        # Pop to the matching open tag; HTML in the wild is not well formed.
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if tag in _BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        reasons = self._look().reasons
        if reasons:
            why = reasons[0]
            n = len(data.strip())
            if n:
                self.hidden[why] += n
                if why != "non-content tag":     # CSS and scripts are not prose
                    self.hidden_text.append(data.strip())
            return
        # Shown on some screens, hidden on others: the household may see it, so
        # Kevin reads it, but the prescan scores it as hidden text too.
        if self._sometimes_hidden() and data.strip():
            self.conditional_chars += len(data.strip())
            self.conditional_text.append(data.strip())
        self.out.append(data)

    def handle_comment(self, data):
        if data.strip():
            self.hidden["html comment"] += len(data.strip())
            self.hidden_text.append(data.strip())


def strip_invisible(text):
    """-> (text without invisible characters, how many were removed)."""
    found = len(INVISIBLE.findall(text or ""))
    without_padding = BLANK_PADDING.sub("", text or "")
    return INVISIBLE.sub("", without_padding), found


def visible_text(html):
    """HTML -> (visible text, report). report = {hidden_chars, reasons, invisible_chars}."""
    p = _Visible(style_rules(html), style_rules(html, top_level_only=False))
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # noqa: BLE001 -- malformed HTML must never crash the run
        pass
    text = "".join(p.out)
    text, invisible = strip_invisible(text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = "\n".join(l.strip() for l in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    # Always-hidden text first, so a long phone-only column cannot push a real
    # display:none instruction past the HIDDEN_TEXT_KEEP cut.
    hidden = strip_invisible(" ".join(p.hidden_text + p.conditional_text))[0][:HIDDEN_TEXT_KEEP]
    return text, {"hidden_chars": sum(p.hidden.values()), "reasons": dict(p.hidden),
                  "invisible_chars": invisible, "hidden_text": hidden,
                  "conditional_chars": p.conditional_chars}


# Link targets the plain part spells out and the HTML shows only as link text:
# URLs, and any <...> autolink -- "Mr. X <x@school.example>", "<(555)%20010-0000>".
# (Measured 2026-10-13 on 16 real mails: without the <...> rule, 4 real
# contact lines were dropped as "not shown".)
_URLISH = re.compile(r"<[^<>\n]{1,200}>|https?://\S+|mailto:\S+|\[image:[^\]]{0,500}\]", re.I)


# "1. " before a list item, also in a quote. The HTML has <ol> there, and no number.
_LIST_NUMBER = re.compile(r"^[>\s]*\d{1,3}\.\s")


def _tokens(text):
    """Words only. Link targets and image placeholders are dropped first: the
    plain part spells them out, the visible HTML shows only the link text."""
    return re.findall(r"[a-z0-9]+", _URLISH.sub(" ", text or "").lower())


def plain_seen_in(plain, visible):
    """Keep only the plain-text lines whose words also appear, in order, in the
    visible HTML. -> (kept text, dropped lines).

    Word-sequence matching, not line matching: plain parts wrap at 76 columns
    and HTML does not, but the words stay in the same order either way.
    """
    seen = " " + " ".join(_tokens(visible)) + " "
    kept, dropped = [], []
    for line in (plain or "").splitlines():
        toks = _tokens(_LIST_NUMBER.sub("", line))
        if not toks or (" " + " ".join(toks) + " ") in seen:
            kept.append(line)
        else:
            dropped.append(line.strip())
    return "\n".join(kept), dropped
