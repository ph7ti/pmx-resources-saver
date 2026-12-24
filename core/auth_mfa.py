from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote


def generate_totp_secret(length: int = 20) -> str:
    """Return a random Base32-encoded TOTP secret without padding."""
    raw = secrets.token_bytes(length)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def _normalize_secret(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    pad_len = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad_len))


def totp_code(secret: str, for_time: float | None = None, period: int = 30, digits: int = 6) -> str:
    """Compute an RFC 6238 TOTP code (HMAC-SHA1)."""
    key = _normalize_secret(secret)
    ts = int(time.time() if for_time is None else for_time)
    counter = ts // period
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code_int).zfill(digits)


def verify_totp(
    secret: str,
    code: str,
    for_time: float | None = None,
    period: int = 30,
    valid_window: int = 1,
) -> bool:
    """Verify a 6-digit TOTP code allowing +/- valid_window steps for clock skew."""
    submitted = str(code or "").strip().replace(" ", "")
    if not submitted.isdigit() or len(submitted) != 6:
        return False
    base_ts = time.time() if for_time is None else for_time
    for offset in range(-valid_window, valid_window + 1):
        expected = totp_code(secret, for_time=base_ts + (offset * period), period=period)
        if hmac.compare_digest(expected, submitted):
            return True
    return False


def build_otpauth_uri(secret: str, username: str, issuer: str = "pmx-resources-saver") -> str:
    label = quote(f"{issuer}:{username}")
    issuer_q = quote(issuer)
    return f"otpauth://totp/{label}?secret={secret}&issuer={issuer_q}&algorithm=SHA1&digits=6&period=30"
