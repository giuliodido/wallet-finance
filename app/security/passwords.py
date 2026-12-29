"""Password hashing (Argon2id) and single-use recovery codes."""

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

MIN_PASSWORD = 12
MAX_PASSWORD = 256
COMMON_PASSWORDS = {"password1234", "password12345", "walletpassword", "123456789012"}

# OWASP Password Storage Cheat Sheet minimum profile: m=19 MiB, t=2, p=1.
_hasher = PasswordHasher(time_cost=2, memory_cost=19_456, parallelism=1)


def validate_password(password: str) -> None:
    """Enforce length and common password rules. Raises ValueError."""
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError("La password deve contenere da 12 a 256 caratteri")
    if not password.strip() or "\x00" in password:
        raise ValueError("Password non valida")
    if password.casefold() in COMMON_PASSWORDS:
        raise ValueError("Scegli una password meno prevedibile")


def hash_secret(value: str) -> str:
    """Hash a secret with Argon2id."""
    return _hasher.hash(value)


def verify_secret(value: str, stored: str) -> bool:
    """Verify a secret against an Argon2 hash without raising."""
    try:
        return _hasher.verify(stored, value)
    except (Argon2Error, InvalidHashError, UnicodeError):
        return False


def recovery_digest(code: str) -> str:
    # Codes carry 128 random bits, so a fast hash is sufficient (no offline guessing surface).
    """Return the digest of a normalised recovery code."""
    return hashlib.sha256(code.strip().replace("-", "").casefold().encode()).hexdigest()


def new_recovery_codes() -> tuple[list[str], list[str]]:
    """Return new recovery codes and their digests."""
    codes = []
    for _ in range(8):
        raw = secrets.token_hex(16)
        codes.append("-".join(raw[i : i + 8] for i in (0, 8, 16, 24)))
    return codes, [recovery_digest(code) for code in codes]
