"""Password hashing and policy.

Hashing uses scrypt from the standard library (memory-hard; OWASP-listed) with a
per-password random salt. Stored format: ``scrypt$N$r$p$salt_b64$hash_b64`` so the
parameters can be raised later and old hashes still verify (``needs_rehash``).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

N, R, P, DKLEN = 2**15, 8, 1, 32
_MAXMEM = 64 * 1024 * 1024

MIN_LENGTH, MAX_LENGTH = 12, 128

# A short deny-list of the most common choices; length + variety rules do the rest.
_COMMON = {
    "password1234", "123456789012", "qwertyuiop12", "letmein12345", "welcome12345",
    "iloveyou1234", "admin1234567", "passw0rd1234", "warmthgrid123", "changeme1234",
}


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, maxmem=_MAXMEM, dklen=DKLEN)
    return f"scrypt${N}${R}${P}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, expected = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                            maxmem=_MAXMEM, dklen=len(base64.b64decode(expected)))
        return hmac.compare_digest(dk, base64.b64decode(expected))
    except (ValueError, TypeError):
        return False


def needs_rehash(stored: str) -> bool:
    try:
        _, n, r, p, *_ = stored.split("$")
        return (int(n), int(r), int(p)) != (N, R, P)
    except ValueError:
        return True


# A fixed hash used to keep timing uniform when an account does not exist.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def policy_problems(password: str, email: str = "", name: str = "") -> list[str]:
    """Human-readable reasons a password is rejected (empty list = acceptable)."""
    problems = []
    if len(password) < MIN_LENGTH:
        problems.append(f"Use at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        problems.append(f"Use at most {MAX_LENGTH} characters.")
    classes = sum([any(c.islower() for c in password), any(c.isupper() for c in password),
                   any(c.isdigit() for c in password), any(not c.isalnum() for c in password)])
    if classes < 3:
        problems.append("Mix at least three of: lowercase, uppercase, numbers, symbols.")
    lowered = password.lower()
    if lowered in _COMMON:
        problems.append("This password is too common.")
    local = email.split("@")[0].lower()
    if len(local) >= 4 and local in lowered:
        problems.append("Don't include your email address.")
    for part in name.lower().split():
        if len(part) >= 4 and part in lowered:
            problems.append("Don't include your name.")
            break
    return problems
