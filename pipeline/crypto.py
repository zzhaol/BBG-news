"""Encrypt digests for the public site. The browser decrypts with WebCrypto.

Format (JSON): {"v":1,"kdf":"PBKDF2-SHA256","iter":N,"salt":b64,"iv":b64,"ct":b64}
Key = PBKDF2-SHA256(password, salt, iter) -> 256-bit AES-GCM key.
ct = AES-GCM ciphertext with the 16-byte tag at the end (WebCrypto format).
"""
from __future__ import annotations

import base64
import json
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 600_000
MIN_PASSWORD_LEN = 16


def _key(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


def encrypt(plaintext: str, password: str, iterations: int = ITERATIONS) -> dict:
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"DIGEST_PASSWORD must be at least {MIN_PASSWORD_LEN} characters")
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(password, salt, iterations)).encrypt(iv, plaintext.encode("utf-8"), None)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": iterations, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def decrypt(blob: dict, password: str) -> str:
    d = lambda k: base64.b64decode(blob[k])  # noqa: E731
    key = _key(password, d("salt"), int(blob["iter"]))
    return AESGCM(key).decrypt(d("iv"), d("ct"), None).decode("utf-8")


def dumps(blob: dict) -> str:
    return json.dumps(blob, separators=(",", ":"))
