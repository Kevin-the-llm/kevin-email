"""imap.py -- IMAP (and SMTP) for Gmail and any other IMAP server.

Stdlib imaplib, no third-party client, for the same reason the rest of the service
gives: every dependency is pinned and scanned, and the protocol is small.

Gmail is IMAP plus three extensions (X-GM-EXT-1):
  * X-GM-THRID   Gmail's own thread id -> RawMessage.gmail_thread_id
  * X-GM-LABELS  a message's labels    -> RawMessage.gmail_labels
  * "[Gmail]/All Mail" holds every message once, whatever its labels, so the
    sync loop reads only that folder and archive/label/spam are label edits
    on a UID that never changes.

Labels in Message.labels (the views read these):
  Gmail system labels become role words: \\Inbox -> "inbox", \\Sent -> "sent",
  \\Draft -> "drafts", \\Important -> "important", \\Trash -> "trash",
  \\Spam -> "spam" (\\Starred is the starred flag, not a label). User labels
  stay as Gmail shows them, e.g. "Kevin/Spam". Other IMAP servers get one
  label per message: the folder's role word, or the folder name for a plain
  folder, plus any IMAP keywords.

Nothing here logs mail words, addresses or subjects.
"""
from __future__ import annotations

import base64
import imaplib
import re
import select
import socket
import ssl
import time
from typing import Iterable, Iterator

from ..interfaces import LoginFailed, ProviderError
from ..logjson import hid, log
from ..models import KEVIN_SPAM_LABEL, Account, Folder, RawMessage, SyncState
from ..sync.telemetry import SINK
from . import hosts, tls
from .google import GoogleLogin, GoogleSignIn, is_google_secret
from .guard import GUARD, LoginGuard

# RFC 2177: re-issue IDLE before 29 minutes. Gmail drops the connection at ~29.
RENEW = 24 * 60
# A blocking read gives up after this; must exceed RENEW (mail_idle.py).
SOCK_TIMEOUT = RENEW + 120
CONNECT_TIMEOUT = 30
# An old connection may be dead without saying so. Someone's tap can be
# waiting on these two, so neither gets SOCK_TIMEOUT.
CHECK_TIMEOUT = 5
GOODBYE_TIMEOUT = 1
# A command that takes longer than this gets a log line.
SLOW_COMMAND_SECONDS = 1.0
# Home routers' NAT tables forget a silent connection
# long before 24 minutes. A probe a minute keeps the path open.
KEEPALIVE_IDLE, KEEPALIVE_INTERVAL, KEEPALIVE_COUNT = 60, 20, 3
FETCH_BATCH = 50
SEARCH_SPAN = 50_000                    # UIDs per SEARCH: answers stay well under 1 MB
FETCH_BYTES = 20 * 1024 * 1024          # one batch holds at most this much mail
MAX_MESSAGE_BYTES = 40 * 1024 * 1024    # bigger: headers only (Gmail takes up to 50 MB)

# Gmail's folders live under "[Gmail]/" or, on older UK and German accounts,
# "[Google Mail]/". All Mail is found by its \All flag, never by name.
GMAIL_PREFIX = re.compile(r"^\[(Gmail|Google Mail)\]/")
GMAIL_SYSTEM = {"\\Inbox": "inbox", "\\Sent": "sent", "\\Draft": "drafts",
                "\\Important": "important", "\\Trash": "trash", "\\Spam": "spam",
                "\\Starred": "starred"}
GMAIL_SYSTEM_BACK = {v: k for k, v in GMAIL_SYSTEM.items()}

SPECIAL_USE = {"\\all": "archive", "\\archive": "archive", "\\sent": "sent",
               "\\drafts": "drafts", "\\trash": "trash", "\\junk": "spam",
               "\\flagged": "starred"}
# Servers without SPECIAL-USE (RFC 6154): guess from common names.
NAME_ROLES = {"sent": "sent", "sent items": "sent", "sent messages": "sent",
              "sent mail": "sent", "drafts": "drafts", "draft": "drafts",
              "trash": "trash", "deleted items": "trash", "deleted messages": "trash",
              "junk": "spam", "spam": "spam", "junk e-mail": "spam",
              "archive": "archive", "archives": "archive", "all mail": "archive"}
# The roles a non-Gmail account syncs, Trash last (Gmail syncs All Mail and Trash).
SYNC_ROLES = ("inbox", "sent", "drafts", "archive", "kevin_spam", "trash")


# ---- modified UTF-7 (RFC 3501 5.1.3), for folder and label names ----------

def mutf7_encode(name: str) -> str:
    out, buf = [], []

    def flush():
        if buf:
            b = base64.b64encode("".join(buf).encode("utf-16-be")).decode().rstrip("=")
            out.append("&" + b.replace("/", ",") + "-")
            buf.clear()

    for ch in name:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def mutf7_decode(name: str) -> str:
    def dec(m):
        s = m.group(1)
        if not s:
            return "&"
        s = s.replace(",", "/")
        return base64.b64decode(s + "=" * (-len(s) % 4)).decode("utf-16-be")
    return re.sub(r"&([A-Za-z0-9+,]*)-", dec, name)


def quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---- reading IMAP responses -------------------------------------------------

_TOKEN = re.compile(rb'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def tokenize(data: bytes):
    """IMAP response text to nested lists of str (quoted strings unescaped,
    NIL to None). Literals ({n}) come through as atoms; callers splice them."""
    stack: list[list] = [[]]
    pos = 0
    while pos < len(data):
        m = _TOKEN.match(data, pos)
        if not m or m.end() == pos:
            break
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            if len(stack) > 1:
                done = stack.pop()
                stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(re.sub(rb"\\(.)", rb"\1", m.group(3)).decode("utf-8", "replace"))
        elif m.group(4):
            atom = m.group(4).decode("utf-8", "replace")
            stack[-1].append(None if atom.upper() == "NIL" else atom)
    while len(stack) > 1:
        done = stack.pop()
        stack[-1].append(done)
    return stack[0]


def _pairs(items: list) -> dict:
    return {str(items[i]).upper(): items[i + 1] for i in range(0, len(items) - 1, 2)}


def parse_fetch(data: list) -> list[tuple[dict, bytes | None]]:
    """imaplib FETCH data to [(attributes, body bytes)]."""
    out = []
    i = 0
    while i < len(data):
        item = data[i]
        body = None
        if isinstance(item, tuple):
            meta, body = item[0], item[1]
            if i + 1 < len(data) and isinstance(data[i + 1], bytes):
                meta += data[i + 1]
                i += 1
        elif isinstance(item, bytes):
            meta = item
        else:
            i += 1
            continue
        i += 1
        toks = tokenize(meta)
        if len(toks) >= 2 and isinstance(toks[1], list):
            out.append((_pairs(toks[1]), body))
    return out


def _first(value):
    """MODSEQ comes as a list of one ("MODSEQ (12)"); take the number."""
    if isinstance(value, list):
        return value[0]
    return value


def role_for(name: str, flags: Iterable[str], delimiter: str | None) -> str:
    if name.upper() == "INBOX":
        return "inbox"
    if name == KEVIN_SPAM_LABEL or (delimiter and name == KEVIN_SPAM_LABEL.replace("/", delimiter)):
        return "kevin_spam"
    for f in flags:
        r = SPECIAL_USE.get(f.lower())
        if r:
            return r
    leaf = name.split(delimiter)[-1] if delimiter else name
    return NAME_ROLES.get(leaf.lower(), "label")


def gmail_label_words(labels: Iterable[str]) -> list[str]:
    """X-GM-LABELS as Message.labels words (see the module doc)."""
    return [GMAIL_SYSTEM.get(lab, lab) for lab in labels if lab != "\\Starred"]


_REFUSED = re.compile(r"\[(AUTHENTICATIONFAILED|AUTHORIZATIONFAILED|EXPIRED)\]"
                      r"|invalid credentials|authentication failed|login failed"
                      r"|incorrect (password|username)|bad (password|credentials)", re.I)
_TRANSIENT = re.compile(r"\[(UNAVAILABLE|LIMIT|INUSE|SERVERBUG|OVERQUOTA)\]"
                        r"|try (again )?later|temporar|too many", re.I)


def credentials_refused(text: str) -> bool:
    """True only for a real wrong-or-revoked password answer (RFC 5530 codes,
    or the usual words when a server sends no code). Anything that says
    "later" is not a refusal."""
    return bool(_REFUSED.search(text)) and not _TRANSIENT.search(text)


class _Reader:
    """A line reader over the socket that can say whether it holds unread
    bytes. imaplib's BufferedReader can't, so IDLE could sleep for 24 minutes
    on an EXISTS line that had already arrived (it lands in the buffer
    together with "+ idling", and select() on the socket sees nothing)."""

    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()

    def _fill(self) -> bool:
        data = self.sock.recv(65536)
        if not data:
            return False
        self.buf += data
        return True

    def buffered(self) -> int:
        return len(self.buf)

    def readline(self, limit: int = -1) -> bytes:
        while True:
            i = self.buf.find(b"\n")
            if i >= 0 or (0 < limit <= len(self.buf)):
                end = i + 1 if i >= 0 else limit
                if 0 < limit < end:
                    end = limit
                out = bytes(self.buf[:end])
                del self.buf[:end]
                return out
            if not self._fill():
                out = bytes(self.buf)
                self.buf.clear()
                return out

    def read(self, n: int = -1) -> bytes:
        while n < 0 or len(self.buf) < n:
            if not self._fill():
                break
        n = len(self.buf) if n < 0 else min(n, len(self.buf))
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def close(self) -> None:
        pass


def _milliseconds_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class StepTimes:
    """How long each step of a connection took, for its log line."""

    def __init__(self):
        self.milliseconds: dict[str, int] = {}
        self._step_started = time.monotonic()

    def finish(self, step: str) -> None:
        """End the current step under this name and start the next one."""
        self.milliseconds[step + "_ms"] = _milliseconds_since(self._step_started)
        self._step_started = time.monotonic()


class _IMAP4_SSL(imaplib.IMAP4_SSL):
    """IMAP4_SSL that connects to an address already checked by hosts.py
    (no second DNS lookup), verifies the certificate for the host NAME, and
    reads through _Reader."""

    def __init__(self, host, port, addr, **kw):
        self._addr = addr
        super().__init__(host, port, **kw)

    def _create_socket(self, timeout):
        sock = socket.create_connection((self._addr, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)

    def _simple_command(self, name, *args):
        """Every command but IDLE goes through here. A slow one is logged by
        name only: its arguments can hold the password or folder names."""
        started = time.monotonic()
        try:
            return super()._simple_command(name, *args)
        finally:
            milliseconds = _milliseconds_since(started)
            if milliseconds > SLOW_COMMAND_SECONDS * 1000:
                command = "UID " + args[0] if name == "UID" else name
                log("imap_slow_command", command=command, ms=milliseconds)

    def open(self, host="", port=imaplib.IMAP4_SSL_PORT, timeout=None):
        super().open(host, port, timeout)
        if not hasattr(self, "_readbuf"):
            # Before 3.14, imaplib reads through a BufferedReader we can't
            # inspect. 3.14+ buffers itself in _readbuf, which we can.
            self.file = _Reader(self.sock)       # before the greeting is read


def buffered(M) -> int:
    """Bytes imaplib has read from the socket but not yet handed out."""
    if hasattr(M, "_readbuf"):                   # Python 3.14+
        return sum(len(b) for b in M._readbuf)
    f = M.__dict__.get("file")
    return f.buffered() if hasattr(f, "buffered") else 0


def keepalive(sock) -> None:
    """TCP keepalive probes, as mail_idle.py. Never raises."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (("TCP_KEEPIDLE", KEEPALIVE_IDLE),
                            ("TCP_KEEPINTVL", KEEPALIVE_INTERVAL),
                            ("TCP_KEEPCNT", KEEPALIVE_COUNT)):
            if hasattr(socket, name):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
    except OSError:
        pass


# ---- one connection ---------------------------------------------------------

class ImapSession:
    """One logged-in IMAP connection (ProviderSession), plus what Mailbox needs."""

    def __init__(self, account: Account, conn: imaplib.IMAP4, gmail: bool,
                 tls_group: str | None):
        self.account = account
        self.M = conn
        self.gmail = gmail
        self.tls_group = tls_group
        self.capabilities = {c.upper() for c in conn.capabilities}
        self._selected: tuple[str, bool] | None = None
        self.uidvalidity: int = 0
        self.uidnext: int = 0
        self._folders: list[Folder] | None = None
        self.delimiter: str | None = "/"

    # -- plumbing

    def _ok(self, typ, data, what: str):
        if typ != "OK":
            raise ProviderError("The mail server said no to %s." % what)
        return data

    def _select(self, folder: Folder, readonly: bool) -> None:
        if self._selected == (folder.id, readonly):
            return
        typ, data = self.M.select(quote(mutf7_encode(folder.id)), readonly=readonly)
        self._ok(typ, data, "opening a folder")
        _, uv = self.M.response("UIDVALIDITY")
        self.uidvalidity = int(uv[0]) if uv and uv[0] else 0
        _, un = self.M.response("UIDNEXT")
        self.uidnext = int(un[0]) if un and un[0] else 0
        self._selected = (folder.id, readonly)

    def _top_uid(self) -> int:
        """The highest UID in the selected folder. Asked fresh each time,
        because UIDNEXT from SELECT goes stale while the folder stays open."""
        typ, data = self.M.uid("FETCH", "*", "(UID)")
        highest = 0
        if typ == "OK":
            for attributes, _ in parse_fetch(data or []):
                if "UID" in attributes:
                    highest = max(highest, int(attributes["UID"]))
        if highest == 0 and self.uidnext:
            highest = self.uidnext - 1
        return highest

    def _search(self, lo: int, hi: int) -> list[int]:
        """UIDs in lo..hi, asked for in windows of SEARCH_SPAN so no answer
        line can pass imaplib's 1 MB limit, however big the mailbox."""
        out: list[int] = []
        for start in range(lo, hi + 1, SEARCH_SPAN):
            end = min(start + SEARCH_SPAN - 1, hi)
            typ, data = self.M.uid("SEARCH", None, "UID", "%d:%d" % (start, end))
            self._ok(typ, data, "searching")
            out += [u for u in (int(x) for x in (data[0] or b"").split()) if start <= u <= end]
        return sorted(set(out))

    def _uids(self, uids: Iterable[int]) -> str:
        return ",".join(str(u) for u in uids)

    # -- ProviderSession

    def list_folders(self) -> list[Folder]:
        typ, data = self.M.list('""', '"*"')
        self._ok(typ, data, "listing folders")
        folders = []
        for item in data:
            if item is None:
                continue
            if isinstance(item, tuple):
                toks = tokenize(item[0])[:2] + [item[1].decode("utf-8", "replace")]
            else:
                toks = tokenize(item)
            if len(toks) < 3 or not isinstance(toks[0], list):
                continue
            flags, delim, raw = toks[0], toks[1], str(toks[2])
            if delim:
                self.delimiter = delim
            if any(f.lower() == "\\noselect" for f in flags):
                continue
            name = mutf7_decode(raw)
            role = role_for(name, flags, delim)
            if self.gmail and role == "archive" and not any(f.lower() == "\\all" for f in flags):
                role = "label"                    # only \All is Gmail's All Mail
            shown = GMAIL_PREFIX.sub("", name) if self.gmail else name
            folders.append(Folder(id=name, account_id=self.account.id,
                                  name="Inbox" if role == "inbox" else shown, role=role))
        self._folders = folders
        return folders

    def folder_for(self, role: str) -> Folder | None:
        for f in self._folders if self._folders is not None else self.list_folders():
            if f.role == role:
                return f
        return None

    def sync_folders(self) -> list[Folder]:
        """What the sync loop reads: All Mail and Trash for Gmail, else the main
        roles. Trash comes last, so a first sync brings the mail that counts."""
        folders = self._folders if self._folders is not None else self.list_folders()
        if self.gmail:
            # All Mail; an account that hides it from IMAP falls back to INBOX.
            all_mail = [f for f in folders if f.role == "archive"][:1] or \
                [f for f in folders if f.role == "inbox"][:1]
            return all_mail + [f for f in folders if f.role == "trash"][:1]
        synced = [f for f in folders if f.role in SYNC_ROLES]
        return sorted(synced, key=lambda f: f.role == "trash")

    def fetch_since(self, folder: Folder, state: SyncState | None,
                    limit: int | None = None) -> Iterator[RawMessage]:
        """New messages after state.last_uid, OLDEST first, so the caller can
        save progress as it goes (a dropped connection on a long first sync
        loses nothing). With no state (or a new UIDVALIDITY) everything, or
        only the newest `limit` messages.

        Batches are capped by bytes as well as count, and a message over
        MAX_MESSAGE_BYTES comes with its headers only, so one huge message
        can't run the service out of memory."""
        self._select(folder, readonly=True)
        last = state.last_uid if state and state.uidvalidity == self.uidvalidity else 0
        top = self._top_uid()
        if limit and not last:
            # First sync: walk back from the top until `limit` are found,
            # never listing a whole 150k-message All Mail in one answer.
            uids: list[int] = []
            hi = top
            while hi >= 1 and len(uids) < limit:
                lo = max(1, hi - SEARCH_SPAN + 1)
                uids = self._search(lo, hi) + uids
                hi = lo - 1
            uids = uids[-limit:]
        else:
            uids = self._search(last + 1, top) if top > last else []
        for batch, big in self._batches(uids):
            yield from self._fetch_batch(folder, batch, headers_only=big)

    def _sizes(self, uids: list[int]) -> dict[int, int]:
        sizes: dict[int, int] = {}
        for start in range(0, len(uids), 500):
            chunk = uids[start:start + 500]
            typ, data = self.M.uid("FETCH", self._uids(chunk), "(UID RFC822.SIZE)")
            self._ok(typ, data, "reading sizes")
            for attrs, _ in parse_fetch(data):
                if "UID" in attrs and "RFC822.SIZE" in attrs:
                    sizes[int(attrs["UID"])] = int(attrs["RFC822.SIZE"])
        return sizes

    def _batches(self, uids: list[int]):
        """[(uids, headers_only)] in UID order, each under FETCH_BYTES."""
        sizes = self._sizes(uids) if uids else {}
        batch: list[int] = []
        total = 0
        for uid in uids:
            size = sizes.get(uid, 0)
            if size > MAX_MESSAGE_BYTES:
                if batch:
                    yield batch, False
                    batch, total = [], 0
                yield [uid], True
                continue
            if batch and (len(batch) >= FETCH_BATCH or total + size > FETCH_BYTES):
                yield batch, False
                batch, total = [], 0
            batch.append(uid)
            total += size
        if batch:
            yield batch, False

    def _fetch_batch(self, folder: Folder, batch: list[int], headers_only: bool = False):
        part = "BODY.PEEK[HEADER]" if headers_only else "BODY.PEEK[]"
        items = "(UID FLAGS %s%s)" % (part, " X-GM-THRID X-GM-LABELS" if self.gmail else "")
        typ, data = self.M.uid("FETCH", self._uids(batch), items)
        self._ok(typ, data, "fetching mail")
        got = {}
        for attrs, body in parse_fetch(data):
            if body is None or "UID" not in attrs:
                continue
            if headers_only:
                body = body.rstrip(b"\r\n") + b"\r\n\r\n"
            got[int(attrs["UID"])] = self._raw(folder, attrs, body)
        for uid in batch:
            if uid in got:
                yield got[uid]

    def _raw(self, folder: Folder, attrs: dict, body: bytes) -> RawMessage:
        flags = frozenset(attrs.get("FLAGS") or [])
        if self.gmail:
            labels = tuple(mutf7_decode(str(x)) for x in (attrs.get("X-GM-LABELS") or []))
            thrid = attrs.get("X-GM-THRID")
            return RawMessage(self.account.id, folder.id, int(attrs["UID"]), body, flags,
                              gmail_thread_id=str(thrid) if thrid else None,
                              gmail_labels=labels)
        return RawMessage(self.account.id, folder.id, int(attrs["UID"]), body, flags)

    def fetch_one(self, folder: Folder, uid: int) -> RawMessage | None:
        """One message by UID (after a move), nothing else."""
        return next(iter(self.fetch_uids(folder, [uid])), None)

    def fetch_uids(self, folder: Folder, uids: Iterable[int]) -> Iterator[RawMessage]:
        """These messages by UID, in UID order, batched like fetch_since.
        UIDs that are gone are skipped."""
        self._select(folder, readonly=True)
        for batch, big in self._batches(sorted(set(uids))):
            yield from self._fetch_batch(folder, batch, headers_only=big)

    def uids_in(self, folder: Folder) -> set[int]:
        """Every UID in the folder now, searched in windows. For finding
        mail deleted in another app."""
        self._select(folder, readonly=True)
        top = self._top_uid()
        if top == 0:
            return set()
        return set(self._search(1, top))

    def changed_since(self, folder: Folder,
                      modseq: int | None) -> tuple[int, list[tuple[int, int]]] | None:
        """Flag and label changes made since `modseq` (RFC 7162 CONDSTORE):
        (highest modseq now, [(modseq, uid)] oldest change first). With no
        modseq, only the highest, as a starting point. None without CONDSTORE."""
        if "CONDSTORE" not in self.capabilities:
            return None
        if modseq is None:
            return self._highest_modseq(folder), []
        self._select(folder, readonly=True)
        # imaplib takes FETCH as (set, items), so the modifier rides with the items.
        typ, data = self.M.uid("FETCH", "1:*", "(UID MODSEQ) (CHANGEDSINCE %d)" % modseq)
        self._ok(typ, data, "reading changes")
        highest = modseq
        changes: list[tuple[int, int]] = []
        for attributes, _ in parse_fetch(data or []):
            if "UID" not in attributes or "MODSEQ" not in attributes:
                continue
            change = _first(attributes["MODSEQ"])
            changes.append((int(change), int(attributes["UID"])))
            highest = max(highest, int(change))
        changes.sort()
        return highest, changes

    def _highest_modseq(self, folder: Folder) -> int:
        """The folder's HIGHESTMODSEQ, from STATUS (fresh, unlike SELECT's)."""
        typ, data = self.M.status(quote(mutf7_encode(folder.id)), "(HIGHESTMODSEQ)")
        self._ok(typ, data, "reading the folder status")
        for item in data or []:
            if not isinstance(item, bytes):
                continue
            tokens = tokenize(item)
            if tokens and isinstance(tokens[-1], list):
                value = _pairs(tokens[-1]).get("HIGHESTMODSEQ")
                if value is not None:
                    return int(_first(value))
        return 0

    def fetch_flags(self, folder: Folder, uids: Iterable[int]) -> dict[int, frozenset[str]]:
        uids = list(uids)
        if not uids:
            return {}
        self._select(folder, readonly=True)
        typ, data = self.M.uid("FETCH", self._uids(uids), "(UID FLAGS)")
        self._ok(typ, data, "reading flags")
        return {int(a["UID"]): frozenset(a.get("FLAGS") or [])
                for a, _ in parse_fetch(data) if "UID" in a}

    def idle(self, folder: Folder, timeout_s: int = RENEW) -> bool:
        """IMAP IDLE until something changes or timeout_s passes (then False:
        a renewal, not a failure). select() on
        the socket rather than a read timeout, because a timed-out read
        poisons imaplib's reader and every renewal becomes a fresh LOGIN."""
        self._select(folder, readonly=True)
        if "IDLE" not in self.capabilities:
            time.sleep(min(timeout_s, 60))       # no push: poll politely
            return True
        M = self.M
        tag = M._new_tag()
        M.send(tag + b" IDLE\r\n")
        changed = False
        resp = M._get_line()
        while resp.startswith(b"*"):             # untagged lines before "+"
            if re.match(rb"\* \d+ (EXISTS|EXPUNGE|FETCH)", resp):
                changed = True
            resp = M._get_line()
        if not resp.startswith(b"+"):
            raise ProviderError("The mail server would not wait for mail (IDLE).")
        deadline = time.monotonic() + timeout_s
        try:
            while not changed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                pending = buffered(M) or (M.sock.pending() if hasattr(M.sock, "pending") else 0)
                if not pending:
                    ready, _, _ = select.select([M.sock], [], [], remaining)
                    if not ready:
                        break
                line = M._get_line()
                if re.match(rb"\* \d+ (EXISTS|EXPUNGE|FETCH)", line):
                    changed = True
                    break
                if line.startswith(b"* BYE"):
                    raise ProviderError("The mail server closed the connection.")
        finally:
            M.send(b"DONE\r\n")
            for _ in range(50):
                line = M._get_line()
                if line.startswith(tag):
                    break
                if re.match(rb"\* \d+ (EXISTS|EXPUNGE|FETCH)", line):
                    changed = True
        return changed

    def set_flags(self, folder: Folder, uid: int, add: set[str], remove: set[str]) -> None:
        self._select(folder, readonly=False)
        for op, flags in (("+FLAGS.SILENT", add), ("-FLAGS.SILENT", remove)):
            if flags:
                typ, data = self.M.uid("STORE", str(uid), op, "(%s)" % " ".join(sorted(flags)))
                self._ok(typ, data, "changing flags")

    def set_labels(self, folder: Folder, uid: int, add: set[str], remove: set[str]) -> None:
        """Gmail labels by Message.labels words ("inbox", "Kevin/Spam")."""
        if not self.gmail:
            # Plain IMAP has keywords, not labels. Keywords are atoms.
            ok = lambda s: re.sub(r"[^A-Za-z0-9_$./-]", "_", s)  # noqa: E731
            return self.set_flags(folder, uid, {ok(x) for x in add}, {ok(x) for x in remove})
        self._select(folder, readonly=False)

        def fmt(lab):
            return GMAIL_SYSTEM_BACK[lab] if lab in GMAIL_SYSTEM_BACK else quote(mutf7_encode(lab))

        for op, labels in (("+X-GM-LABELS.SILENT", add), ("-X-GM-LABELS.SILENT", remove)):
            if labels:
                typ, data = self.M.uid("STORE", str(uid), op,
                                       "(%s)" % " ".join(fmt(x) for x in sorted(labels)))
                self._ok(typ, data, "changing labels")

    def move(self, folder: Folder, uid: int, to: Folder) -> int | None:
        """Move one message. Returns its UID in `to` when the server says."""
        self._select(folder, readonly=False)
        target = quote(mutf7_encode(to.id))
        if "MOVE" in self.capabilities:
            typ, data = self.M.uid("MOVE", str(uid), target)
            self._ok(typ, data, "moving mail")
            _, cu = self.M.response("COPYUID")
            return self._copyuid(cu, data)
        typ, data = self.M.uid("COPY", str(uid), target)
        self._ok(typ, data, "copying mail")
        new = self._copyuid(self.M.response("COPYUID")[1], data)
        self.delete(folder, uid)
        return new

    @staticmethod
    def _copyuid(untagged, tagged) -> int | None:
        for chunk in list(untagged or []) + list(tagged or []):
            if not chunk:
                continue
            text = chunk if isinstance(chunk, bytes) else str(chunk).encode()
            m = re.search(rb"(?:COPYUID\s+)?\d+\s+[\d:,]+\s+(\d+)\s*\]?", text)
            if m:
                return int(m.group(1))
        return None

    def delete(self, folder: Folder, uid: int) -> None:
        """Remove one message (drafts, and the old copy after a COPY).

        Only UID EXPUNGE (UIDPLUS) removes exactly one message. A plain
        EXPUNGE would also purge everything other clients merely marked
        \\Deleted, so without UIDPLUS the message is only marked."""
        self._select(folder, readonly=False)
        typ, data = self.M.uid("STORE", str(uid), "+FLAGS.SILENT", "(\\Deleted)")
        self._ok(typ, data, "deleting")
        if "UIDPLUS" in self.capabilities:
            typ, data = self.M.uid("EXPUNGE", str(uid))
            self._ok(typ, data, "deleting")

    def append(self, folder: Folder, rfc822: bytes, flags: set[str]) -> int:
        typ, data = self.M.append(quote(mutf7_encode(folder.id)),
                                  "(%s)" % " ".join(sorted(flags)) if flags else None,
                                  None, rfc822)
        self._ok(typ, data, "saving mail")
        for chunk in data or []:
            m = re.search(rb"APPENDUID\s+\d+\s+(\d+)", chunk or b"")
            if m:
                return int(m.group(1))
        # No UIDPLUS: find it by its Message-ID.
        m = re.search(rb"(?im)^message-id:\s*(<[^>\r\n]+>)", rfc822)
        if m:
            self._selected = None
            self._select(folder, readonly=True)
            typ, found = self.M.uid("SEARCH", None, "HEADER", "Message-ID", quote(m.group(1).decode()))
            ids = (found[0] or b"").split() if typ == "OK" and found else []
            if ids:
                return int(ids[-1])
        raise ProviderError("The mail server saved the message but did not say where.")

    def ensure_folder(self, name: str) -> Folder:
        """The folder called `name` (e.g. Kevin/Spam), made if missing."""
        wire = name.replace("/", self.delimiter) if self.delimiter else name
        for f in self._folders if self._folders is not None else self.list_folders():
            if f.id == wire:
                return f
        typ, data = self.M.create(quote(mutf7_encode(wire)))
        if typ != "OK" and b"exist" not in b" ".join(d or b"" for d in data).lower():
            raise ProviderError("The mail server would not make the %s folder." % name)
        self._folders = None
        for f in self.list_folders():
            if f.id == wire:
                return f
        return Folder(wire, self.account.id, name.split("/")[-1], role_for(wire, [], self.delimiter))

    def noop(self) -> None:
        """Check that the connection still answers, and soon. After an error
        the connection is only good for close()."""
        self.M.sock.settimeout(CHECK_TIMEOUT)
        self._ok(*self.M.noop(), "checking the connection")
        self.M.sock.settimeout(SOCK_TIMEOUT)

    def interrupt(self) -> None:
        """Cut the connection now, from any thread, without saying goodbye.
        Whatever waits on it, such as idle(), fails at once."""
        try:
            # Not M.sock.shutdown: that drops TLS first, and a write by the
            # other thread could then go out unencrypted.
            socket.socket.shutdown(self.M.sock, socket.SHUT_RDWR)
        except OSError:                              # already closed
            pass

    def close(self) -> None:
        """Say goodbye and hang up, without waiting long for the answer."""
        try:
            self.M.sock.settimeout(GOODBYE_TIMEOUT)
            self.M.logout()
        except Exception:  # noqa: BLE001 -- closing a dead connection is fine
            # logout() hangs up only after an answer.
            self._hang_up()

    def _hang_up(self) -> None:
        try:
            self.M.shutdown()
        except Exception:  # noqa: BLE001 -- already hung up
            pass


# ---- the provider -----------------------------------------------------------

class ImapProvider:
    """MailProvider for Gmail (gmail=True) and any IMAP+SMTP server."""

    def __init__(self, kind: str = "imap", gmail: bool | None = None,
                 ssl_context: ssl.SSLContext | None = None,
                 guard: LoginGuard = GUARD, metrics=SINK,
                 allow_hosts: set[str] | None = None, any_port: bool = False,
                 google: GoogleSignIn | None = None):
        self.kind = kind
        self.google = google                     # None: app passwords only
        self.allow_hosts = allow_hosts           # None: KEVINMAIL_HOST_ALLOWLIST
        self.any_port = any_port                 # unit tests only
        self.gmail = (kind == "gmail") if gmail is None else gmail
        self.ssl_context = ssl_context
        self.guard = guard
        self.metrics = metrics

    def _ctx(self) -> ssl.SSLContext:
        return self.ssl_context or tls.context()

    def _record_group(self, account: Account, leg: str, group: str | None) -> None:
        if leg == "imap":
            self.metrics.clear("kevinmail_tls_group_info", account=account.id)
            self.metrics.set("kevinmail_tls_group_info",
                             {"account": account.id, "group": group or "unknown"}, 1)
        if tls.is_post_quantum(group):
            self.metrics.inc("kevinmail_pq_connections_total", {"leg": leg})

    def _google_login(self, account: Account, secret: str) -> GoogleLogin | None:
        """Google's sign-in for this account, or None for a password. Asks
        Google for an access token when there is no current one."""
        if not self.gmail or not is_google_secret(secret):
            return None
        self.guard.check(account.id, secret)
        try:
            return GoogleLogin(self.google, secret)
        except LoginFailed:
            self.guard.refused(account.id, secret)
            self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "refused"})
            log("google_sign_in_ended", account=account.id, user=hid(account.username))
            raise

    @staticmethod
    def _log_in_with_google(M: imaplib.IMAP4, account: Account, google_login: GoogleLogin) -> None:
        """AUTHENTICATE XOAUTH2. A refusal comes as a second challenge, which
        needs an empty answer before Google says NO."""
        def answer(challenge: bytes) -> bytes:
            if challenge:
                return b""
            return google_login.xoauth2(account.username).encode()
        M.authenticate("XOAUTH2", answer)

    def connect(self, account: Account, password: str) -> ImapSession:
        self.guard.check(account.id, password)
        steps = StepTimes()
        addr = hosts.checked_address(account.imap_host, account.imap_port,
                                     hosts.IMAP_PORTS, self.allow_hosts, self.any_port)
        steps.finish("address")
        google_login = self._google_login(account, password)
        steps.finish("google_token")
        ctx = self._ctx()
        try:
            M = _IMAP4_SSL(account.imap_host, account.imap_port, addr,
                           ssl_context=ctx, timeout=CONNECT_TIMEOUT)
        except (OSError, ssl.SSLError, imaplib.IMAP4.error) as e:
            self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "error"})
            log("imap_connect_failed", account=account.id, error=type(e).__name__)
            raise ProviderError("Could not reach the mail server.") from e
        steps.finish("connect")
        try:
            self.guard.before(account.id, password, "imap")
        except ProviderError:
            M.shutdown()
            raise
        try:
            if google_login is not None:
                self._log_in_with_google(M, account, google_login)
            else:
                M.login(account.username, password.replace(" ", "") if self.gmail else password)
        except imaplib.IMAP4.abort as e:          # EOF or garbage mid-login: a network problem
            M.shutdown()
            self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "error"})
            raise ProviderError("The mail server dropped the connection.") from e
        except imaplib.IMAP4.error as e:
            M.shutdown()
            if not credentials_refused(str(e)):
                # [UNAVAILABLE], [LIMIT], "try again later": the password may be
                # fine. Back off; never lock the account for this.
                self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "error"})
                log("imap_login_unavailable", account=account.id)
                raise ProviderError("The mail server can't sign in right now.") from e
            if google_login is not None and not google_login.refused_for_good():
                self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "error"})
                log("imap_access_token_ended", account=account.id)
                raise ProviderError("Google's login needs a new start. Try again.") from e
            self.guard.refused(account.id, password)
            self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "refused"})
            log("imap_login_refused", account=account.id, user=hid(account.username))
            raise LoginFailed("The mail server refused the password.") from e
        except (OSError, ssl.SSLError) as e:
            self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "error"})
            raise ProviderError("The mail server dropped the connection.") from e
        steps.finish("login")
        self.guard.ok(account.id)
        self.metrics.inc("kevinmail_imap_login_total", {"account": account.id, "result": "ok"})
        M.sock.settimeout(SOCK_TIMEOUT)
        keepalive(M.sock)
        group = tls.negotiated_group(M.sock, account.imap_host, account.imap_port, ctx, addr)
        steps.finish("tls_check")
        self._record_group(account, "imap", group)
        log("imap_connected", account=account.id, tls_group=group or "unknown",
            gmail=self.gmail, **steps.milliseconds)
        return ImapSession(account, M, self.gmail, group)

    def send(self, account: Account, password: str, rfc822: bytes,
             recipients: list[str]) -> None:
        from .smtp import send
        addr = hosts.checked_address(account.smtp_host, account.smtp_port,
                                     hosts.SMTP_PORTS, self.allow_hosts, self.any_port)
        send(account, password, rfc822, recipients, ctx=self._ctx(), addr=addr,
             guard=self.guard, gmail=self.gmail,
             google_login=self._google_login(account, password),
             on_group=lambda g: self._record_group(account, "smtp", g))
