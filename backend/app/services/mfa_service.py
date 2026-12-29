"""T3.3: TOTP (RFC 6238) multi-factor authentication helpers.

Implemented with the Python standard library only (hmac/hashlib/base64) so no
new dependency is needed. Codes are 6 digits, SHA-1, 30-second period — the
parameters every common authenticator app (Google Authenticator, Authy,
1Password, Microsoft Authenticator) understands.

Replay protection: each successful verification returns the matched time-step
counter. Callers persist it on the user and pass it back as ``last_counter`` so
the same code (or an older one) can never be accepted twice.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Optional, Tuple
from urllib.parse import quote

DIGITS = 6
PERIOD = 30
WINDOW = 1
ISSUER = "Instant Workflow"


def generate_secret() -> str:
    """Return a fresh 160-bit base32 secret (32 characters, no padding)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    cleaned = (secret or "").strip().replace(" ", "").upper()
    padding = "=" * ((8 - len(cleaned) % 8) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def _hotp(key: bytes, counter: int, digits: int = DIGITS) -> str:
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % (10 ** digits):0{digits}d}"


def totp_code(secret: str, timestamp: Optional[float] = None) -> str:
    """Return the current 6-digit code for a secret (utility for tests/clients)."""
    ts = time.time() if timestamp is None else timestamp
    return _hotp(_decode_secret(secret), int(ts // PERIOD), DIGITS)


def verify_totp(
    secret: Optional[str],
    code: Optional[str],
    timestamp: Optional[float] = None,
    window: int = WINDOW,
    last_counter: Optional[int] = None,
) -> Tuple[bool, Optional[int]]:
    """Check a 6-digit TOTP code against a secret.

    Accepts the current time step plus/minus ``window`` steps. Returns
    ``(True, matched_counter)`` on success and ``(False, None)`` otherwise.
    A code whose counter is not greater than ``last_counter`` is rejected.
    """
    if not secret or code is None:
        return False, None
    cleaned = str(code).strip().replace(" ", "")
    if len(cleaned) != DIGITS or not cleaned.isdigit():
        return False, None
    try:
        key = _decode_secret(secret)
    except Exception:
        return False, None

    ts = time.time() if timestamp is None else timestamp
    base = int(ts // PERIOD)
    for offset in range(-window, window + 1):
        counter = base + offset
        if counter < 0:
            continue
        expected = _hotp(key, counter, DIGITS)
        if hmac.compare_digest(expected, cleaned):
            if last_counter is not None and counter <= last_counter:
                return False, None
            return True, counter
    return False, None


def build_otpauth_url(secret: str, account_name: str, issuer: str = ISSUER) -> str:
    """Return a provisioning URI for authenticator apps / QR encoders."""
    # Keep the issuer:account separator literal (the common provisioning format).
    label = f"{quote(issuer)}:{quote(account_name or 'user')}"
    return (
        f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"
        f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD}"
    )
