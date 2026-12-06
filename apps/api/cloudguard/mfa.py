"""Two-factor authentication: TOTP (RFC 6238, works with Google/Microsoft Authenticator, 1Password, Authy) and recovery codes."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.fernet import InvalidToken

from .crypto import _fernet

STEP = 30
DIGITS = 6
WINDOW = 1  # accept the previous and next 30 s step for clock drift
RECOVERY_COUNT = 10


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.upper().replace(" ", "")
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(secret: str, counter: int) -> str:
    mac = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(code).zfill(DIGITS)


def totp_now(secret: str, at: float | None = None) -> str:
    return hotp(secret, int((at if at is not None else time.time()) // STEP))


def verify_totp(secret: str, code: str, last_counter: int | None, at: float | None = None) -> int | None:
    """Return the matched time-step counter, or None. A counter at or before last_counter is a replay and is refused."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != DIGITS:
        return None
    now = int((at if at is not None else time.time()) // STEP)
    for c in range(now - WINDOW, now + WINDOW + 1):
        if last_counter is not None and c <= last_counter:
            continue
        if hmac.compare_digest(hotp(secret, c), code):
            return c
    return None


def otpauth_url(secret: str, email: str, issuer: str = "CloudGuard") -> str:
    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def _norm_recovery(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


def new_recovery_codes() -> tuple[list[str], list[str]]:
    """Plain codes to show once (xxxxx-xxxxx) and their hashes to store."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    plain = ["".join(secrets.choice(alphabet) for _ in range(5)) + "-" + "".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(RECOVERY_COUNT)]
    return plain, [hashlib.sha256(_norm_recovery(p).encode()).hexdigest() for p in plain]


def use_recovery_code(hashes: list[str] | None, code: str) -> list[str] | None:
    """Return the remaining hashes if the code matched (it is consumed), else None."""
    h = hashlib.sha256(_norm_recovery(code).encode()).hexdigest()
    for i, stored in enumerate(hashes or []):
        if hmac.compare_digest(stored, h):
            return [x for j, x in enumerate(hashes) if j != i]
    return None


# A short-lived ticket proves the password step passed, so the code step can finish sign-in without a session yet.
TICKET_TTL = 300


def make_ticket(user_id: str, purpose: str = "mfa") -> str:
    return _fernet().encrypt(f"{purpose}:{user_id}".encode()).decode()


def read_ticket(ticket: str, purpose: str = "mfa", ttl: int = TICKET_TTL) -> str | None:
    try:
        raw = _fernet().decrypt(ticket.encode(), ttl=ttl).decode()
    except (InvalidToken, ValueError):
        return None
    p, _, uid = raw.partition(":")
    return uid if p == purpose else None
