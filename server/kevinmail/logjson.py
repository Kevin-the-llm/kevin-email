"""logjson.py -- one JSON line per event to stdout, for Alloy and Loki.

The rule (same as debug-drop): no mail words, no addresses, no subjects.
Pass ids through hid() before logging them.
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import sys

# A keyed hash, so nobody with log access can test guesses ("is this
# alex@...?"). The key comes from a Secret. Without it, a random key
# per process: still safe, but ids then only match within one run.
_KEY = os.environ.get("KEVINMAIL_LOG_KEY", "").encode() or secrets.token_bytes(32)


def hid(value: str) -> str:
    """A short, stable stand-in for an id or address in a log line."""
    return hmac.new(_KEY, value.encode(), hashlib.sha256).hexdigest()[:16]


def log(event: str, **fields) -> None:
    line = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "event": event, **fields}
    sys.stdout.write(json.dumps(line, default=str) + "\n")
    sys.stdout.flush()
