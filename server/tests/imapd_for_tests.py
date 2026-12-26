"""imapd_for_tests.py -- a small IMAP server over TLS, for the tests only.

Speaks just enough IMAP4rev1 for the provider, the sync loop and Mailbox:
LOGIN, LIST, SELECT/EXAMINE, UID SEARCH/FETCH/STORE/MOVE/COPY/EXPUNGE,
APPEND (APPENDUID), CREATE, IDLE, NOOP, LOGOUT, CONDSTORE (STATUS
HIGHESTMODSEQ, FETCH MODSEQ and CHANGEDSINCE), and in gmail mode
X-GM-THRID and X-GM-LABELS with Gmail's folder names. One process, many
connections, shared mailboxes; deliver() drops mail in and wakes IDLE.

Not a real server: no auth beyond one user, no partial fetches, no charset
searches. Never used outside server/tests.
"""
from __future__ import annotations

import base64
import os
import re
import select
import shutil
import socketserver
import ssl
import subprocess
import tempfile
import threading

GMAIL_BOXES = {"INBOX": None, "[Gmail]/All Mail": "\\All", "[Gmail]/Drafts": "\\Drafts",
               "[Gmail]/Sent Mail": "\\Sent", "[Gmail]/Trash": "\\Trash",
               "[Gmail]/Spam": "\\Junk", "[Gmail]/Starred": "\\Flagged"}
PLAIN_BOXES = {"INBOX": None, "Sent": "\\Sent", "Drafts": "\\Drafts", "Trash": "\\Trash",
               "Archive": "\\Archive", "Junk": "\\Junk"}

_TOK = re.compile(rb'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|(\x00\d+)|([^\s()"]+))')


def make_cert(folder: str) -> tuple[str, str]:
    """A throwaway self-signed cert for 127.0.0.1 (needs the openssl CLI)."""
    if not shutil.which("openssl"):
        raise unittest_skip("openssl command not found")
    cert, key = os.path.join(folder, "c.pem"), os.path.join(folder, "k.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                    "ec_paramgen_curve:P-256", "-nodes", "-keyout", key, "-out", cert,
                    "-days", "2", "-subj", "/CN=127.0.0.1",
                    "-addext", "subjectAltName=IP:127.0.0.1"],
                   check=True, capture_output=True)
    return cert, key


def unittest_skip(why):
    import unittest
    return unittest.SkipTest(why)


class Msg:
    def __init__(self, uid, data, flags=(), labels=(), thrid=None):
        self.uid, self.data = uid, data
        self.flags = set(flags)
        self.labels = list(labels)
        self.thrid = thrid
        self.modseq = 0


class Box:
    def __init__(self, name, special, uidvalidity):
        self.name, self.special = name, special
        self.uidvalidity, self.next_uid = uidvalidity, 1
        self.msgs: list[Msg] = []
        self.highest_modseq = 1

    def add(self, data, flags=(), labels=(), thrid=None) -> Msg:
        m = Msg(self.next_uid, data, flags, labels, thrid)
        self.next_uid += 1
        self.msgs.append(m)
        self.touch(m)
        return m

    def touch(self, m: Msg) -> None:
        """Give a changed message the next modseq (RFC 7162)."""
        self.highest_modseq += 1
        m.modseq = self.highest_modseq


def _tokens(data: bytes, lits: list[bytes]):
    stack = [[]]
    pos = 0
    while pos < len(data):
        m = _TOK.match(data, pos)
        if not m or m.end() == pos:
            break
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            done = stack.pop()
            stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(re.sub(rb"\\(.)", rb"\1", m.group(3)).decode())
        elif m.group(4):
            stack[-1].append(lits[int(m.group(4)[1:])])
        else:
            stack[-1].append(m.group(5).decode())
    return stack[0]


def _uidset(spec: str, uids: list[int]) -> list[int]:
    out = []
    top = max(uids, default=0)
    for part in spec.split(","):
        a, _, b = part.partition(":")
        lo = top if a == "*" else int(a)
        hi = lo if not b else (top if b == "*" else int(b))
        lo, hi = min(lo, hi), max(lo, hi)
        out += [u for u in uids if lo <= u <= hi]
    return sorted(set(out))


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


class ImapServer:
    def __init__(self, gmail=False, user="alex@example.com", password="app-password",
                 gmail_prefix="[Gmail]"):
        self.gmail, self.user, self.password = gmail, user, password
        self.prefix = gmail_prefix
        self.access_token: str | None = None  # XOAUTH2 lets this one in
        self.login_reply: str | None = None   # e.g. "NO [UNAVAILABLE] try later"
        self.drop_on_login = False            # hang up mid-login
        self.silent_on: set[str] = set()      # commands that never get an answer
        self.idle_burst = False               # send "+ idling" and EXISTS together
        self.idling = threading.Event()       # a client has started IDLE
        self.bodies_served = 0
        self.searches = 0
        self.condstore = True
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.boxes: dict[str, Box] = {}
        for i, (name, special) in enumerate((GMAIL_BOXES if gmail else PLAIN_BOXES).items()):
            name = name.replace("[Gmail]", gmail_prefix)
            self.boxes[name] = Box(name, special, 1000 + i)
        self.logins = 0
        self.failed_logins = 0
        self.next_thrid = 9000
        self._dir = tempfile.mkdtemp()
        cert, key = make_cert(self._dir)
        self.cert = cert
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    Conn(server, self.connection, self.rfile, self.wfile).run()
                except (OSError, ssl.SSLError):
                    pass            # a client hung up (e.g. a TLS group probe)

        class TLSServer(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

            def get_request(self):
                sock, addr = self.socket.accept()
                return ctx.wrap_socket(sock, server_side=True), addr

        self.tcp = TLSServer(("127.0.0.1", 0), Handler)
        self.port = self.tcp.server_address[1]
        threading.Thread(target=self.tcp.serve_forever, daemon=True).start()

    def client_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context(cafile=self.cert)
        return ctx

    def close(self):
        self.tcp.shutdown()
        self.tcp.server_close()
        shutil.rmtree(self._dir, ignore_errors=True)

    @property
    def main(self) -> Box:
        return self.boxes[self.prefix + "/All Mail" if self.gmail else "INBOX"]

    def deliver(self, data: bytes, box: str | None = None, flags=(), labels=None,
                thrid=None) -> Msg:
        with self.lock:
            b = self.boxes[box] if box else self.main
            if self.gmail and labels is None:
                labels = ["\\Inbox"]
            if self.gmail and thrid is None:
                self.next_thrid += 1
                thrid = self.next_thrid
            m = b.add(data, flags, labels or (), thrid)
            self.changed.notify_all()
            return m

    def expunge(self, m: Msg, box: str | None = None) -> None:
        """Delete a message for good, as another client would."""
        with self.lock:
            (self.boxes[box] if box else self.main).msgs.remove(m)
            self.changed.notify_all()

    def change(self, m: Msg, flags=None, labels=None, box: str | None = None) -> None:
        """Change a message's flags or Gmail labels, as another client would."""
        with self.lock:
            if flags is not None:
                m.flags = set(flags)
            if labels is not None:
                m.labels = list(labels)
            (self.boxes[box] if box else self.main).touch(m)
            self.changed.notify_all()


class Conn:
    def __init__(self, server: ImapServer, sock, rfile, wfile):
        self.s, self.sock, self.rfile, self.wfile = server, sock, rfile, wfile
        self.box: Box | None = None
        self.readonly = False
        self.authed = False

    def out(self, line: str | bytes):
        self.wfile.write((line.encode() if isinstance(line, str) else line) + b"\r\n")
        self.wfile.flush()

    def read_command(self):
        lits = []
        line = self.rfile.readline()
        if not line:
            return None
        buf = b""
        while True:
            m = re.search(rb"\{(\d+)\}\r?\n$", line)
            if not m:
                buf += line.rstrip(b"\r\n")
                break
            buf += line[:m.start()] + b"\x00%d" % len(lits)
            self.out("+ go")
            lits.append(self.rfile.read(int(m.group(1))))
            line = self.rfile.readline()
        return _tokens(buf, lits)

    def run(self):
        self.out("* OK test imapd ready")
        while True:
            try:
                toks = self.read_command()
            except (OSError, ssl.SSLError):
                return
            if not toks:
                return
            tag, cmd, args = toks[0], str(toks[1]).upper(), toks[2:]
            if cmd in self.s.silent_on:
                continue
            try:
                if cmd == "UID":
                    sub, args = str(args[0]).upper(), args[1:]
                    done = getattr(self, "uid_" + sub.lower())(tag, args)
                else:
                    done = getattr(self, "c_" + cmd.lower())(tag, args)
            except AttributeError:
                self.out("%s BAD unknown command" % tag)
                continue
            if done == "bye":
                return

    def caps(self):
        caps = "IMAP4rev1 IDLE UIDPLUS MOVE SPECIAL-USE AUTH=PLAIN"
        if self.s.condstore:
            caps += " CONDSTORE"
        if self.s.gmail:
            caps += " X-GM-EXT-1"
        return caps

    def c_capability(self, tag, args):
        self.out("* CAPABILITY " + self.caps())
        self.out(tag + " OK done")

    def c_login(self, tag, args):
        if self.s.drop_on_login:
            return "bye"
        if self.s.login_reply:
            self.out("%s %s" % (tag, self.s.login_reply))
            return
        with self.s.lock:
            if args[0] == self.s.user and args[1] == self.s.password:
                self.s.logins += 1
                self.authed = True
                self.out("%s OK [CAPABILITY %s] logged in" % (tag, self.caps()))
            else:
                self.s.failed_logins += 1
                self.out(tag + " NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    def c_authenticate(self, tag, args):
        """XOAUTH2 as Gmail does it: a refusal is a challenge first."""
        self.out("+ ")
        first = base64.b64decode(self.rfile.readline()).decode()
        wanted = "user=%s\x01auth=Bearer %s\x01\x01" % (self.s.user, self.s.access_token)
        if first == wanted:
            with self.s.lock:
                self.s.logins += 1
                self.authed = True
            self.out("%s OK [CAPABILITY %s] logged in" % (tag, self.caps()))
            return
        with self.s.lock:
            self.s.failed_logins += 1
        self.out("+ " + base64.b64encode(b'{"status":"400"}').decode())
        self.rfile.readline()
        self.out(tag + " NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    def c_logout(self, tag, args):
        self.out("* BYE bye")
        self.out(tag + " OK bye")
        return "bye"

    def c_noop(self, tag, args):
        self.out(tag + " OK noop")

    def c_list(self, tag, args):
        with self.s.lock:
            if self.s.gmail:
                self.out('* LIST (\\HasChildren \\Noselect) "/" %s' % _q(self.s.prefix))
            for b in self.s.boxes.values():
                flags = "\\HasNoChildren" + (" " + b.special if b.special else "")
                self.out('* LIST (%s) "/" %s' % (flags, _q(b.name)))
        self.out(tag + " OK list")

    def c_create(self, tag, args):
        with self.s.lock:
            name = str(args[0])
            if name in self.s.boxes:
                self.out(tag + " NO [ALREADYEXISTS] Mailbox exists")
                return
            self.s.boxes[name] = Box(name, None, 5000 + len(self.s.boxes))
        self.out(tag + " OK created")

    def _select(self, tag, args, readonly):
        with self.s.lock:
            b = self.s.boxes.get(str(args[0]))
            if not b:
                self.out(tag + " NO no such mailbox")
                return
            self.box, self.readonly = b, readonly
            self.out("* FLAGS (\\Answered \\Flagged \\Deleted \\Seen \\Draft)")
            self.out("* %d EXISTS" % len(b.msgs))
            self.out("* OK [UIDVALIDITY %d] UIDs valid" % b.uidvalidity)
            self.out("* OK [UIDNEXT %d] next" % b.next_uid)
        self.out("%s OK [%s] selected" % (tag, "READ-ONLY" if readonly else "READ-WRITE"))

    def c_status(self, tag, args):
        with self.s.lock:
            b = self.s.boxes.get(str(args[0]))
            if not b:
                self.out(tag + " NO no such mailbox")
                return
            self.out("* STATUS %s (HIGHESTMODSEQ %d)" % (_q(b.name), b.highest_modseq))
        self.out(tag + " OK status")

    def c_select(self, tag, args):
        self._select(tag, args, False)

    def c_examine(self, tag, args):
        self._select(tag, args, True)

    def c_append(self, tag, args):
        name = str(args[0])
        flags = next((a for a in args[1:] if isinstance(a, list)), [])
        data = args[-1]
        with self.s.lock:
            b = self.s.boxes.get(name)
            if not b:
                self.out(tag + " NO [TRYCREATE] no such mailbox")
                return
            labels = None
            if self.s.gmail:
                labels = ["\\Draft"] if "Drafts" in name else []
            m = self.s.deliver(data, name, flags, labels)
            self.out("%s OK [APPENDUID %d %d] appended" % (tag, b.uidvalidity, m.uid))

    def _fetch_line(self, seq, m, items):
        parts = ["UID %d" % m.uid]
        want = " ".join(str(x) for x in (items if isinstance(items, list) else [items])).upper()
        if "FLAGS" in want:
            parts.append("FLAGS (%s)" % " ".join(sorted(m.flags)))
        if self.s.gmail and "X-GM-THRID" in want:
            parts.append("X-GM-THRID %d" % (m.thrid or 0))
        if self.s.gmail and "X-GM-LABELS" in want:
            parts.append("X-GM-LABELS (%s)" % " ".join(
                lab if lab.startswith("\\") else _q(lab) for lab in m.labels))
        if "RFC822.SIZE" in want:
            parts.append("RFC822.SIZE %d" % len(m.data))
        if "MODSEQ" in want:
            parts.append("MODSEQ (%d)" % m.modseq)
        if "INTERNALDATE" in want:
            parts.append('INTERNALDATE "05-Dec-2026 10:00:00 -0600"')
        head = ("* %d FETCH (" % seq + " ".join(parts)).encode()
        if "BODY.PEEK[HEADER]" in want:
            hdr = re.split(rb"\r?\n\r?\n", m.data, maxsplit=1)[0] + b"\r\n\r\n"
            self.wfile.write(head + b" BODY[HEADER] {%d}\r\n" % len(hdr) + hdr + b")\r\n")
        elif "BODY" in want:
            self.s.bodies_served += 1
            self.wfile.write(head + b" BODY[] {%d}\r\n" % len(m.data) + m.data + b")\r\n")
        else:
            self.wfile.write(head + b")\r\n")
        self.wfile.flush()

    def uid_fetch(self, tag, args):
        changed_since = None
        if len(args) > 2 and isinstance(args[2], list) and str(args[2][0]).upper() == "CHANGEDSINCE":
            changed_since = int(args[2][1])
        with self.s.lock:
            msgs = self.box.msgs
            uids = _uidset(str(args[0]), [m.uid for m in msgs])
            for seq, m in enumerate(msgs, 1):
                if m.uid not in uids:
                    continue
                if changed_since is not None and m.modseq <= changed_since:
                    continue
                self._fetch_line(seq, m, args[1])
        self.out(tag + " OK fetched")

    def uid_search(self, tag, args):
        with self.s.lock:
            self.s.searches += 1
            msgs = self.box.msgs
            words = [str(a) for a in args if a is not None]
            if words and words[0].upper() == "UID":
                hits = _uidset(words[1], [m.uid for m in msgs])
            elif words and words[0].upper() == "HEADER":
                needle = words[2].encode()
                hits = [m.uid for m in msgs if needle in m.data]
            else:
                hits = [m.uid for m in msgs]
        self.out("* SEARCH" + "".join(" %d" % u for u in hits))
        self.out(tag + " OK searched")

    def uid_store(self, tag, args):
        spec, op, values = str(args[0]), str(args[1]).upper(), args[2]
        values = values if isinstance(values, list) else [values]
        with self.s.lock:
            msgs = self.box.msgs
            uids = _uidset(spec, [m.uid for m in msgs])
            for seq, m in enumerate(msgs, 1):
                if m.uid not in uids:
                    continue
                target = m.labels if "X-GM-LABELS" in op else None
                if target is not None:
                    for v in values:
                        if op.startswith("+") and v not in target:
                            target.append(v)
                        elif op.startswith("-") and v in target:
                            target.remove(v)
                else:
                    if op.startswith("+"):
                        m.flags |= set(values)
                    elif op.startswith("-"):
                        m.flags -= set(values)
                    else:
                        m.flags = set(values)
                self.box.touch(m)
                if ".SILENT" not in op:
                    self._fetch_line(seq, m, ["FLAGS"])
            self.s.changed.notify_all()
        self.out(tag + " OK stored")

    def _copy(self, args, move):
        with self.s.lock:
            dest = self.s.boxes.get(str(args[1]))
            if dest is None:
                return None
            uids = _uidset(str(args[0]), [m.uid for m in self.box.msgs])
            pairs = []
            for m in [m for m in self.box.msgs if m.uid in uids]:
                n = dest.add(m.data, m.flags - {"\\Deleted"}, m.labels, m.thrid)
                pairs.append((m.uid, n.uid))
            if move:
                for seq in sorted((i for i, m in enumerate(self.box.msgs, 1) if m.uid in uids),
                                  reverse=True):
                    del self.box.msgs[seq - 1]
                    self.out("* %d EXPUNGE" % seq)
            self.s.changed.notify_all()
            return dest, pairs

    def uid_move(self, tag, args):
        r = self._copy(args, True)
        if r is None:
            self.out(tag + " NO [TRYCREATE] no such mailbox")
            return
        dest, pairs = r
        if pairs:
            self.out("* OK [COPYUID %d %s %s] moved" % (
                dest.uidvalidity, ",".join(str(a) for a, _ in pairs),
                ",".join(str(b) for _, b in pairs)))
        self.out(tag + " OK moved")

    def uid_copy(self, tag, args):
        r = self._copy(args, False)
        if r is None:
            self.out(tag + " NO [TRYCREATE] no such mailbox")
            return
        dest, pairs = r
        self.out("%s OK [COPYUID %d %s %s] copied" % (
            tag, dest.uidvalidity, ",".join(str(a) for a, _ in pairs),
            ",".join(str(b) for _, b in pairs)))

    def _expunge(self, only=None):
        with self.s.lock:
            for seq in range(len(self.box.msgs), 0, -1):
                m = self.box.msgs[seq - 1]
                if "\\Deleted" in m.flags and (only is None or m.uid in only):
                    del self.box.msgs[seq - 1]
                    self.out("* %d EXPUNGE" % seq)

    def uid_expunge(self, tag, args):
        self._expunge(set(_uidset(str(args[0]), [m.uid for m in self.box.msgs])))
        self.out(tag + " OK expunged")

    def c_expunge(self, tag, args):
        self._expunge()
        self.out(tag + " OK expunged")

    def c_idle(self, tag, args):
        with self.s.lock:
            seen = len(self.box.msgs)
            if self.s.idle_burst:
                # Both lines in one TLS record: the client must not lose the
                # second one in its read buffer.
                self.wfile.write(b"+ idling\r\n* %d EXISTS\r\n" % (seen + 1))
                self.wfile.flush()
                self.box.add(b"Subject: burst\r\n\r\nx\r\n")
                seen += 1
            else:
                self.out("+ idling")
        self.s.idling.set()
        while True:
            ready, _, _ = select.select([self.sock], [], [], 0.05)
            if ready or self.sock.pending():
                line = self.rfile.readline()
                if not line or line.strip().upper() == b"DONE":
                    break
            with self.s.lock:
                now = len(self.box.msgs)
                if now != seen:
                    self.out("* %d EXISTS" % now)
                    seen = now
        self.out(tag + " OK idle done")



# ---- shared bits for the sync tests ----------------------------------------

# server/. The API contract and the test mail are in ../shared.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIL = os.path.join(ROOT, "..", "shared", "fixtures", "mail")


def fixture(name: str) -> bytes:
    with open(os.path.join(MAIL, name), "rb") as f:
        return f.read()


def fixtures() -> dict[str, bytes]:
    return {n: fixture(n) for n in sorted(os.listdir(MAIL)) if n.endswith(".eml")}
