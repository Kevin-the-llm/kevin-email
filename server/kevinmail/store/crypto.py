"""crypto.py -- encryption at rest for the store.

One 32-byte master key comes from the KEVINMAIL_STORE_KEY secret (base64).
HKDF-SHA256 turns it into separate keys, so no key is used for two jobs:

  seal    AES-256-GCM for every mail field, attachment and password.
  blind   HMAC-SHA256 "blind index" tokens, so the search index, label and
          Message-ID lookups never hold a readable word.
  cursor  HMAC-SHA256 tag on page cursors, so a cursor can't be forged.

AES-256 keeps a 128-bit margin against Grover's algorithm, so the at-rest
layer is already post-quantum. Each value gets a fresh 96-bit random nonce
and is bound to where it lives (table, row, column) as associated data, so
a ciphertext copied into another row or another person's row won't open.

Sealed format: b"\\x01" (format/key version) + nonce(12) + ciphertext+tag.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ENV_VAR = "KEVINMAIL_STORE_KEY"
_VERSION = b"\x01"
_NONCE = 12


class StoreKeyError(ValueError):
    """The store key is missing, malformed, or not the key the store was made with."""


class Keyring:
    def __init__(self, master_key: bytes):
        if not isinstance(master_key, (bytes, bytearray)) or len(master_key) != 32:
            raise StoreKeyError("The store key must be 32 bytes.")
        self._aead = AESGCM(_derive(master_key, b"kevinmail/store/seal/v1"))
        self._blind = _derive(master_key, b"kevinmail/store/blind/v1")
        self._cursor = _derive(master_key, b"kevinmail/store/cursor/v1")

    @classmethod
    def from_env(cls, environ=os.environ) -> "Keyring":
        value = environ.get(ENV_VAR, "")
        if not value:
            raise StoreKeyError("%s is not set." % ENV_VAR)
        try:
            raw = base64.b64decode(value.strip(), validate=True)
        except (binascii.Error, ValueError):
            raise StoreKeyError("%s is not valid base64." % ENV_VAR) from None
        return cls(raw)

    @staticmethod
    def new_key_b64() -> str:
        """A fresh key for the Secret: python -m kevinmail.store.crypto"""
        return base64.b64encode(os.urandom(32)).decode()

    def seal(self, plaintext: bytes, where: str) -> bytes:
        nonce = os.urandom(_NONCE)
        return _VERSION + nonce + self._aead.encrypt(nonce, plaintext, where.encode())

    def open(self, sealed: bytes, where: str) -> bytes:
        if not sealed or sealed[:1] != _VERSION:
            raise StoreKeyError("Unknown sealed format.")
        nonce, body = sealed[1:1 + _NONCE], sealed[1 + _NONCE:]
        # InvalidTag propagates: wrong key, tampering, or moved ciphertext.
        return self._aead.decrypt(nonce, body, where.encode())

    def blind(self, scope: str, value: str, size: int = 16) -> str:
        """A stable, unreadable token for value within scope (hex)."""
        mac = hmac.new(self._blind, scope.encode() + b"\x00" + value.encode(),
                       hashlib.sha256)
        return mac.hexdigest()[:size * 2]

    def tag(self, data: bytes) -> bytes:
        return hmac.new(self._cursor, data, hashlib.sha256).digest()[:12]


def _derive(master: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(master)


if __name__ == "__main__":
    print(Keyring.new_key_b64())
