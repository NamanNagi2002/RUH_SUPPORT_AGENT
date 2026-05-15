"""AES-GCM encryption for caller phone numbers at rest.

PHONE_ENCRYPTION_KEY is base64-encoded 32 bytes. Each encryption gets a fresh
12-byte nonce; ciphertext is stored as base64(nonce || ct || tag)."""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings


def _key() -> bytes:
    raw = base64.b64decode(get_settings().PHONE_ENCRYPTION_KEY)
    if len(raw) != 32:
        raise RuntimeError(f"PHONE_ENCRYPTION_KEY must decode to 32 bytes; got {len(raw)}.")
    return raw


def encrypt_phone(plaintext: str) -> str:
    aes = AESGCM(_key())
    nonce = os.urandom(12)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), associated_data=None)
    return base64.b64encode(nonce + ct).decode("ascii")


def decrypt_phone(blob: str) -> str:
    raw = base64.b64decode(blob)
    if len(raw) < 12 + 16:
        raise ValueError("ciphertext too short to be valid AES-GCM output")
    nonce, ct = raw[:12], raw[12:]
    aes = AESGCM(_key())
    return aes.decrypt(nonce, ct, associated_data=None).decode("utf-8")


def phone_last4(plaintext: str) -> str:
    digits = "".join(c for c in plaintext if c.isdigit())
    return digits[-4:] if len(digits) >= 4 else digits.rjust(4, "0")


def redact_phone(plaintext: str) -> str:
    return f"***-***-{phone_last4(plaintext)}"
