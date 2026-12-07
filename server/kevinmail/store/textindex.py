"""textindex.py -- words for the search index, and snippets with highlights.

The index never holds a readable word. tokens() splits text into normalized
words (lowercase, accents folded), and the store turns each one into a
blind token (crypto.Keyring.blind) before it reaches FTS5. A query goes
through the same steps, so matching works while a stolen copy of the
database only shows hex.

snippet() is used after a match, on the decrypted message, to find the
words to bold. It is public so the API can use it on any Message.
"""
from __future__ import annotations

import re
import unicodedata

_WORD = re.compile(r"\w+", re.UNICODE)
# Scripts written without spaces between words: Han, Hiragana, Katakana,
# Thai, Lao, Khmer, Myanmar. Each character is its own token, and a query
# word in these scripts becomes a phrase of characters.
_UNSPACED = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u31f0-\u31ff"
    "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003134f]")
MAX_TOKEN = 40           # longer "words" are base64 blobs, not words
PREFIX_MIN, PREFIX_MAX = 3, 6
SNIPPET = 160


def normalize(word: str) -> str:
    """Lowercase with accents folded, so "Café" and "cafe" match."""
    decomposed = unicodedata.normalize("NFKD", word.casefold())
    kept = []
    for char in decomposed:
        if not unicodedata.combining(char):
            kept.append(char)
    return "".join(kept)


def _split(word: str) -> list[str]:
    """A \\w+ run, split so each unspaced-script character stands alone."""
    if not _UNSPACED.search(word):
        return [word]
    pieces, run = [], ""
    for char in word:
        if _UNSPACED.match(char):
            if run:
                pieces.append(run)
                run = ""
            pieces.append(char)
        else:
            run += char
    if run:
        pieces.append(run)
    return pieces


def _words(text: str):
    """(normalized word, start, end) in order."""
    for match in _WORD.finditer(text or ""):
        position = match.start()
        for piece in _split(match.group()):
            word = normalize(piece)
            if word and len(word) <= MAX_TOKEN:
                yield word, position, position + len(piece)
            position += len(piece)


def tokens(text: str) -> list[str]:
    """Normalized words in order (positions matter for phrase search)."""
    words = []
    for word, _start, _end in _words(text):
        words.append(word)
    return words


def prefixes(words: list[str]) -> list[str]:
    """Distinct short prefixes, so "invo" finds "invoice"."""
    seen = set()
    for word in words:
        longest = min(len(word) - 1, PREFIX_MAX)
        for length in range(PREFIX_MIN, longest + 1):
            seen.add(word[:length])
    return sorted(seen)


def address_tokens(email: str, name: str = "") -> list[str]:
    """What a from: filter can match: the whole address, its domain, the
    part before @, and each word of the display name."""
    email = (email or "").strip().lower()
    found = []
    if email:
        found.append("@" + email)
        if "@" in email:
            local, _, domain = email.rpartition("@")
            found.append("@" + domain)
            found.extend(tokens(local))
            # every parent domain, so from:example.com matches mail.example.com
            labels = domain.split(".")
            for start in range(1, len(labels) - 1):
                found.append("@" + ".".join(labels[start:]))
    found.extend(tokens(name))
    return found


def has_phrase(words: list[str], phrase: tuple[str, ...]) -> bool:
    """True if phrase appears in words, in order and side by side."""
    length = len(phrase)
    for start in range(len(words) - length + 1):
        if tuple(words[start:start + length]) == phrase:
            return True
    return False


def query_terms(query: str) -> list[tuple[str, ...]]:
    """Split a query into terms; a "quoted phrase" is one multi-word term."""
    terms: list[tuple[str, ...]] = []
    for phrase, bare in re.findall(r'"([^"]*)"|(\S+)', query or ""):
        if phrase:
            words = tokens(phrase)
            if len(words) > 1:
                terms.append(tuple(words))
            elif words:
                terms.append((words[0],))
            continue
        for match in _WORD.finditer(bare):
            words = tokens(match.group())
            if len(words) > 1:          # 請求書 -> the phrase 請 求 書
                terms.append(tuple(words))
            elif words:
                terms.append((words[0],))
    return terms


def _matches_word(word: str, query_words: set) -> bool:
    """A query word, or a word that starts with a long enough query word."""
    if word in query_words:
        return True
    for query_word in query_words:
        if len(query_word) >= PREFIX_MIN and word.startswith(query_word):
            return True
    return False


def _hits(text: str, query_words: set, phrases: list) -> list[tuple[int, int]]:
    """[start, end) of every matching word or phrase in text."""
    sequence = list(_words(text))
    found = set()
    for index, (word, start, end) in enumerate(sequence):
        if _matches_word(word, query_words):
            found.add((start, end))
        for phrase in phrases:
            window = sequence[index:index + len(phrase)]
            window_words = tuple(item[0] for item in window)
            if window_words == phrase:
                found.add((start, window[-1][2]))
    return sorted(found)


def snippet(text: str, query: str, size: int = SNIPPET) -> tuple[str, list[tuple[int, int]]]:
    """A piece of text around the first match, and [start, end) ranges of
    every matching word in it."""
    text = " ".join((text or "").split())
    terms = query_terms(query)
    if not terms:
        return text[:size], []
    query_words, phrases = set(), []
    for term in terms:
        if len(term) == 1:
            query_words.add(term[0])
        else:
            phrases.append(term)
    found = _hits(text, query_words, phrases)
    start = 0
    if found and found[0][0] > size // 3:
        start = text.rfind(" ", 0, found[0][0] - size // 3) + 1
    piece = text[start:start + size]
    if start + size < len(text):
        cut = piece.rfind(" ")
        if cut > size // 2:
            piece = piece[:cut]
    lead = "…" if start > 0 else ""
    ranges = []
    for hit_start, hit_end in found:
        if hit_start >= start and hit_end <= start + len(piece):
            ranges.append((hit_start - start + len(lead), hit_end - start + len(lead)))
    return lead + piece, ranges
